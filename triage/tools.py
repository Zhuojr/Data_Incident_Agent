'''
    工具
    get_incident          这次运行发生了什么
    get_lineage           某个模型的上游 / 下游 / 源表
    get_blast_radius      影响面（下游模型 + 行数）
    get_recent_changes    最近 N 天上游变更事件
    get_quality_findings  质量检查结果
    get_sample_rows       抽样看数据
'''

import sqlite3
import config
from pipline import lineage
import datetime

def get_incident(run_result,findings):

    results=run_result.get('results',{})
    failed=[name for name in results if results[name].get('status')=='failed']
    blocked=[name for name in results if results[name].get('blocked')=='blocked']
    ok = [name for name in results if results[name].get("status") == "ok"]

    return {
        "total_models": len(results),
        "ok": ok,
        "failed": failed,
        "blocked": blocked,
        "first_failed": failed[0] if failed else None,
        "quality_findings": len(findings),
        "healthy": not failed and not findings,
        "errors": dict((name, results[name].get("error")) for name in failed),
    }

def get_lineage(manifest, model):

    return {
        "model": model,
        "upstream": lineage.upstream(manifest, model),
        "downstream": lineage.downstream(manifest, model),
        "raws": lineage.upstream_raws(manifest, model),
        "layer": manifest["models"].get(model, {}).get("layer"),
    }

def get_blast_radius(manifest,model,db_path=None):

    db_path=db_path or config.DB_PATH
    conn=sqlite3.connect(db_path)
    try:
        rows=[]
        for name in lineage.descendants_and_self(manifest,model):
            if name==model:
                continue
            try:
                count=conn.execute( "SELECT COUNT(*) FROM %s" % name).fetchone()[0]

            except sqlite3.Error:
                count=None

            rows.append({"model": name,
                         "layer": manifest["models"].get(name, {}).get("layer"),
                         "row_count": count})
        return rows
    finally:
        conn.close()

def get_recent_changes(db_path,tables,days=None):

    days = days or config.EVENT_LOOKBACK_DAYS
    db_path = db_path or config.DB_PATH
    cutoff = (datetime.datetime.now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    if not tables:
        return []

    placeholders = ", ".join(["?"] * len(tables))

    sql = ("SELECT event_time, table_name, change_type, column_name, detail "
           "FROM raw_change_events WHERE table_name IN (%s) "
           "AND event_time >= ? "
           "ORDER BY event_time DESC, event_id DESC" % placeholders)
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(sql, list(tables)+[cutoff]).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    return [{"event_time": r[0], "table_name": r[1], "change_type": r[2],
             "column_name": r[3], "detail": r[4]} for r in rows]


def get_quality_findings(findings, model=None):

    if model:
        return [f for f in findings if f["model"] == model]
    return list(findings)

def get_sample_rows(db_path,table,limit=5):

    db_path=db_path or config.DB_PATH
    conn=sqlite3.connect(db_path)
    try:
        cursor = conn.execute("SELECT * FROM %s LIMIT %d" % (table, int(limit)))
        columns = [d[0] for d in cursor.description]
        rows = [list(r) for r in cursor.fetchall()]
        return {"table": table, "columns": columns, "rows": rows}
    except sqlite3.Error as exc:
        return {"table": table, "error": str(exc), "columns": [], "rows": []}
    finally:
        conn.close()

TOOL_SPECS = [
    {"name": "get_incident",
     "description": "查看本次 pipeline 运行失败概况：哪些模型失败、哪些被阻塞、第一个失败的是谁。",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_lineage",
     "description": "查看某个模型的上游、下游和读取的 raw 源表。判断故障范围时先调它。",
     "parameters": {"type": "object",
                    "properties": {"model": {"type": "string"}},
                    "required": ["model"]}},
    {"name": "get_blast_radius",
     "description": "查看某个模型的下游影响面，以及下游每个模型当前的行数。",
     "parameters": {"type": "object",
                    "properties": {"model": {"type": "string"}},
                    "required": ["model"]}},
    {"name": "get_recent_changes",
     "description": "查看最近几天上游 raw 表的变更事件（删列、清空、重复推送、枚举漂移等）。",
     "parameters": {"type": "object",
                    "properties": {"tables": {"type": "array",
                                              "items": {"type": "string"}}},
                    "required": ["tables"]}},
    {"name": "get_quality_findings",
     "description": "查看数据质量检查结果：空表、行数骤降/暴涨、列缺失、关键列空值率。",
     "parameters": {"type": "object",
                    "properties": {"model": {"type": "string"}}}},
    {"name": "get_sample_rows",
     "description": "抽样查看某张表的数据，用于确认字段和数据形态。",
     "parameters": {"type": "object",
                    "properties": {"table": {"type": "string"},
                                   "limit": {"type": "integer"}},
                    "required": ["table"]}},
]

