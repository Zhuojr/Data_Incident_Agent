import json
import os
import re
import sqlite3
import time

import config

REF_RE = re.compile(r"\{\{\s*ref\(\s*['\"]([^'\"]+)['\"]\s*\)\s*\}\}")
RAW_RE = re.compile(r"\b(?:from|join)\s+(raw_[A-Za-z0-9_]+)", re.I)

def load_models(models_dir=None):
    #扫描models目录
    model_dir=models_dir or config.MODELS_DIR
    models={}

    for dirpath,_dirnames,filenames in os.walk(model_dir):
        layer=os.path.basename(dirpath)
        if layer =="models":
            continue

        for filename in sorted(filenames):
            if not filename.endswith(".sql"):
                continue
            name=filename[:-4]
            path=os.path.join(dirpath,filename)

            with open(path,encoding="utf-8") as handle:
                sql=handle.read()

            refs = []
            for ref in REF_RE.findall(sql):
                if ref not in refs:
                    refs.append(ref)
            raws = []
            for table in RAW_RE.findall(sql):
                if table not in raws:
                    raws.append(table)

            models[name] = {
                "name": name,
                "layer": layer,
                "path": path,
                "sql": sql,
                "refs": refs,
                "raws": raws,
            }
    return models


def topo_sort(models):
    """Kahn 拓扑排序。有环或引用了不存在的模型都会抛 ValueError。"""
    names = set(models)
    for name, model in models.items():
        for ref in model["refs"]:
            if ref not in names:
                raise ValueError(
                    "模型 %s 引用了不存在的模型 %s" % (name, ref))

    indegree = dict((name, 0) for name in names)
    children = dict((name, []) for name in names)
    for name, model in models.items():
        for ref in model["refs"]:
            indegree[name] += 1
            children[ref].append(name)

    ready = sorted([n for n in names if indegree[n] == 0])
    order = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for child in sorted(children[current]):
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
        ready.sort()

    if len(order) != len(names):
        raise ValueError("模型依赖存在环：%s" % sorted(names - set(order)))
    return order


def run(db_path=None, models=None, write=True):
    """
    跑一遍全量 pipeline。

    返回 {"order": [...], "results": {模型: {...}}}。
    每个模型的结果字段：status / error / row_count / columns / duration_ms
    """
    db_path = db_path or config.DB_PATH
    models = models or load_models()
    order = topo_sort(models)

    conn = sqlite3.connect(db_path)
    results = {}

    for name in order:
        model = models[name]
        failed_upstream = [r for r in model["refs"]
                           if results.get(r, {}).get("status") != "ok"]
        if failed_upstream:
            results[name] = {
                "status": "blocked",
                "error": "上游失败：%s" % ", ".join(failed_upstream),
                "row_count": 0,
                "columns": [],
                "duration_ms": 0,
            }
            continue

        sql = REF_RE.sub(lambda match: match.group(1), model["sql"]).strip()
        if sql.endswith(";"):
            sql = sql[:-1]

        started = time.time()
        try:
            conn.execute("DROP TABLE IF EXISTS %s" % name)
            conn.execute("CREATE TABLE %s AS %s" % (name, sql))
            columns = [row[1] for row in
                       conn.execute("PRAGMA table_info(%s)" % name).fetchall()]
            row_count = conn.execute(
                "SELECT COUNT(*) FROM %s" % name).fetchone()[0]
            conn.commit()
            results[name] = {
                "status": "ok",
                "error": None,
                "row_count": row_count,
                "columns": columns,
                "duration_ms": int((time.time() - started) * 1000),
            }
        except Exception as exc:                      # noqa: BLE001
            conn.rollback()
            results[name] = {
                "status": "failed",
                "error": "%s: %s" % (type(exc).__name__, exc),
                "row_count": 0,
                "columns": [],
                "duration_ms": int((time.time() - started) * 1000),
            }
    conn.close()

    if write:
        write_artifacts(models, order, results)
    return {"order": order, "results": results}


def write_artifacts(models, order, results):
    """写 manifest.json / run_results.json，返回 manifest 字典。"""
    _ensure_dir(config.TARGET_DIR)

    manifest_models = {}
    for name in order:
        model = models[name]
        result = results.get(name, {})
        manifest_models[name] = {
            "layer": model["layer"],
            "refs": model["refs"],
            "raws": model["raws"],
            "columns": result.get("columns", []),
            "row_count": result.get("row_count", 0),
        }
    manifest = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "order": order,
        "models": manifest_models,
    }
    _write_json(config.MANIFEST_PATH, manifest)

    run_results = {
        "generated_at": manifest["generated_at"],
        "results": results,
    }
    _write_json(config.RUN_RESULTS_PATH, run_results)
    return manifest

def write_baseline(results, path=None):
    """
    固化成基线：行数 + 列名。。
    """
    path = path or config.BASELINE_PATH
    _ensure_dir(config.TARGET_DIR)
    baseline = {}
    for name, result in results.items():
        if result.get("status") == "ok":
            baseline[name] = {
                "row_count": result["row_count"],
                "columns": result["columns"],
            }
    _write_json(path, baseline)
    return baseline


def load_baseline(path=None):
    path = path or config.BASELINE_PATH
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _ensure_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path)


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    outcome = run()
    print("%-24s %-8s %8s %8s" % ("模型", "状态", "行数", "耗时ms"))
    for name in outcome["order"]:
        r = outcome["results"][name]
        print("%-24s %-8s %8d %8d" % (
            name, r["status"], r["row_count"], r["duration_ms"]))