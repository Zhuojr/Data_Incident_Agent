import json
import sqlite3

from pipline import runner

MODEL_PREFIX = "model."
SOURCE_PREFIX = "source."

def load_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)

def to_graph(manifest):
    nodes = manifest.get("nodes") or {}
    sources = manifest.get("sources") or {}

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

    return {
        "generated_at": (manifest.get("metadata") or {}).get(
            "generated_at", ""),
        "order": order,
        "models": models,
    }

def to_run_results(run_results, graph=None, db_path=None):
    """dbt run_results 转内部 run_results"""
    uid_to_name = {}
    if graph:
        uid_to_name = dict(
            ("model." + name, name) for name in graph["models"])

    results = {}

    for item in run_results.get("results") or []:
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
        _fill_row_counts(results, db_path)
    return {"generated_at": (run_results.get("metadata") or {}).get(
        "generated_at", ""), "results": results}

def build_baseline(graph, results, db_path):

    _fill_row_counts(results["results"], db_path)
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
    if status in ("success", "pass"):
        return "ok"
    if status in ("skipped",):
        return "blocked"
    return "failed"


def _fill_row_counts(results, db_path):
    conn = sqlite3.connect(db_path)
    try:
        for name, item in results.items():
            try:
                item["row_count"] = conn.execute(
                    "SELECT COUNT(*) FROM %s" % name).fetchone()[0]
            except sqlite3.Error:
                item["row_count"] = 0
    finally:
        conn.close()