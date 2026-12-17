import json
import os

from pipline import runner, warehouse

MODEL_PREFIX = "model."
SOURCE_PREFIX = "source."

def load_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)

def to_graph(manifest, db_path=None, attaches=None):
    nodes = manifest.get("nodes") or {}
    sources = manifest.get("sources") or {}

    internal_models = manifest.get("models")
    if not nodes and isinstance(internal_models, dict):
        models = {}
        for name, meta in internal_models.items():
            models[name] = {
                "layer": meta.get("layer") or "model",
                "refs": list(meta.get("refs") or []),
                "raws": list(meta.get("raws") or []),
                "columns": list(meta.get("columns") or []),
                "row_count": meta.get("row_count") or 0,
                "relation": meta.get("relation") or name,
            }
        order = manifest.get("order") or runner.topo_sort(
            dict((name, {"refs": meta["refs"]}) for name, meta in models.items()))
        return {
            "generated_at": manifest.get("generated_at") or "",
            "order": order,
            "models": models,
        }

    uid_to_name = {}
    models = {}

    for uid, node in nodes.items():
        if node.get("resource_type") != "model":
            continue
        name = node.get("name") or _tail(uid)

        if name in models:
            raise ValueError(
                "模型名重复：%s（%s 与 %s）。多 package 项目请改用带包名"
                "的唯一名。" % (name, uid_to_name.get(uid, "?"), uid))

        uid_to_name[uid] = name
        models[name] = {
            "layer": _layer(node),
            "refs": [],
            "raws": [],
            "columns": sorted((node.get("columns") or {}).keys()),
            "row_count": 0,
            # dbt 的物理表名（"db"."schema"."tbl"），DSH 侧查数仓要用它
            "relation": node.get("relation_name") or name,
        }

    for uid, name in uid_to_name.items():
        node = nodes[uid]
        parents = (node.get("depends_on") or {}).get("nodes") or []

        for parent in parents:
            if parent in uid_to_name:
                models[name]["refs"].append(uid_to_name[parent])

            elif parent.startswith(SOURCE_PREFIX):
                raw = _source_table(parent, sources)
                if raw and raw not in models[name]["raws"]:
                    models[name]["raws"].append(raw)

    order = runner.topo_sort(
        dict((name, {"refs": meta["refs"]}) for name, meta in models.items()))

    graph = {
        "generated_at": (manifest.get("metadata") or {}).get(
            "generated_at", ""),
        "order": order,
        "models": models,
    }

    # 有物理库时，用真实列覆盖 manifest 的"声明列"
    # —— 否则 dbt 模式下 column_missing 永远误报（声明列 << 物理列）
    if db_path:
        _enrich_columns(graph, db_path, attaches)
    return graph

def to_run_results(run_results, graph=None, db_path=None, attaches=None):
    """dbt run_results 转内部 run_results"""
    uid_to_name = {}
    if graph:
        uid_to_name = dict(
            ("model." + name, name) for name in graph["models"])

    raw_results = run_results.get("results") or []

    if isinstance(raw_results, dict):
        data = dict(raw_results)
        if db_path:
            _fill_row_counts(data, db_path, graph, attaches)
        return {
            "generated_at": (run_results.get("generated_at")
                             or (run_results.get("metadata") or {}).get(
                                 "generated_at", "")),
            "results": data,
        }

    results = {}

    for item in raw_results:
        uid = item.get("unique_id") or ""
        if not uid.startswith(MODEL_PREFIX):
            continue
        name = uid_to_name.get(uid) or _tail(uid)
        results[name] = {
            "status": _status(item.get("status")),
            "error": item.get("message") or None,
            "row_count": 0,
            "columns": [],
            "duration_ms": int(float(item.get("execution_time") or 0) * 1000),
        }

    if db_path:
        _fill_row_counts(results, db_path, graph, attaches)
    return {"generated_at": (run_results.get("metadata") or {}).get(
        "generated_at", ""), "results": results}

def build_baseline(graph, results, db_path, attaches=None):

    _fill_row_counts(results["results"], db_path, graph, attaches)
    for name, item in results["results"].items():
        item["columns"] = list(graph["models"].get(name, {}).get("columns") or [])
    return runner.write_baseline(results["results"])


def check_parent_map(manifest, graph):
    """
    用 parent_map 交叉验证 depends_on 的映射结果。
    返回不一致的列表，空列表表示一致。
    """
    mismatch = []
    parent_map = manifest.get("parent_map") or {}
    name_of = dict((uid, node.get("name"))
                   for uid, node in (manifest.get("nodes") or {}).items())

    for uid, parent_uids in parent_map.items():
        if not uid.startswith(MODEL_PREFIX):
            continue

        name = name_of.get(uid) or _tail(uid)
        expect = sorted(name_of[p] for p in parent_uids if p in name_of)
        actual = sorted(graph["models"].get(name, {}).get("refs") or [])

        if expect != actual:
            mismatch.append({"model": name, "parent_map": expect,
                             "depends_on": actual})
    return mismatch


def _tail(unique_id):
    return unique_id.split(".")[-1]


def _layer(node):
    path = (node.get("original_file_path") or node.get("path") or "")
    path = path.replace("\\", "/")
    for layer in ("staging", "intermediate", "mart"):
        if "/%s/" % layer in "/" + path:
            return layer
    return "model"


def _source_table(uid, sources):
    source = sources.get(uid) or {}
    return source.get("identifier") or source.get("name") or _tail(uid)


def _status(status):
    status = (status or "").lower()
    if status in ("success", "pass", "ok"):
        return "ok"
    if status in ("skipped", "blocked"):
        return "blocked"
    return "failed"


def _relations(graph):
    if not graph:
        return {}
    return dict((name, meta.get("relation") or name)
                for name, meta in graph["models"].items())


def _enrich_columns(graph, db_path, attaches=None):
    """用物理库的真实列覆盖 graph 里的声明列。失败时保持原样（不阻断分诊）。"""
    if not os.path.exists(db_path):
        return
    try:
        _kind, conn = warehouse.connect(db_path, read_only=True,
                                        attaches=attaches)
    except Exception:
        return
    try:
        for name, meta in graph["models"].items():
            try:
                real = warehouse.columns(conn, meta.get("relation") or name)
            except Exception:
                continue
            if real:
                meta["columns"] = sorted(real)
    finally:
        conn.close()


def _fill_row_counts(results, db_path, graph=None, attaches=None):
    if not db_path or not os.path.exists(db_path):
        return results
    relations = _relations(graph)
    _kind, conn = warehouse.connect(db_path, read_only=True,
                                    attaches=attaches)
    try:
        error = warehouse.errors_of(conn)
        for name, item in results.items():
            try:
                item["row_count"] = warehouse.count_rows(
                    conn, relations.get(name, name))
            except error:
                item["row_count"] = 0
    finally:
        conn.close()
    return results
