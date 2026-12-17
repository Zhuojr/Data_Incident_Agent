import argparse
import json
import os

import config
from pipline import dbt_adapter, lineage, openlineage, quality, runner, warehouse
from triage import heuristic

def main(argv=None):
    parser = argparse.ArgumentParser(prog="main.py dbt", description="dbt 分诊")

    parser.add_argument("--manifest", required=True)
    parser.add_argument("--run-results", required=True)
    parser.add_argument("--events", default=None,
                        help="OpenLineage 事件（jsonl 或 json）")
    parser.add_argument("--db", default=config.DB_PATH,
                        help="数仓路径：SQLite 或 DuckDB 都行（按文件魔数自动识别）")
    parser.add_argument("--state", default=os.path.join(config.TARGET_DIR,
                                                        "ol_state.json"),
                        help="OpenLineage 上次 schema 状态")
    parser.add_argument("--ops-db", default=None,
                        help="events 写入哪个库（默认写进 --db）")
    parser.add_argument("--rebuild-baseline", action="store_true",
                        help="用本次运行重建基线（dbt 模式首次接入时用一次）")
    parser.add_argument("--attach", action="append", default=[],
                        metavar="ALIAS=PATH",
                        help="把 SQLite 源库挂进 DuckDB（view 依赖它），"
                             "例如 --attach src=../Data_Incident_Agent/warehouse.db")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv or [])

    attaches = []
    for item in args.attach:
        if "=" not in item:
            print("--attach 需要 ALIAS=PATH 形式，收到：%s" % item)
            return 1
        alias, path = item.split("=", 1)
        attaches.append((alias.strip(), os.path.abspath(path.strip())))

    for path in (args.manifest, args.run_results):
        if not os.path.exists(path):
            print("文件不存在：%s" % path)
            return 1

    if args.db and os.path.exists(args.db):
        print("数仓：%s（%s）" % (args.db, warehouse.detect(args.db)))
    if attaches:
        print("附加库：%s" % ", ".join("%s=%s" % pair for pair in attaches))

    manifest = dbt_adapter.load_json(args.manifest)
    graph = dbt_adapter.to_graph(manifest, db_path=args.db, attaches=attaches)
    results = dbt_adapter.to_run_results(
        dbt_adapter.load_json(args.run_results), graph=graph, db_path=args.db,
        attaches=attaches)
    print("模型数：%d，执行结果：%d" % (len(graph["models"]),
                                    len(results["results"])))

    mismatch = dbt_adapter.check_parent_map(manifest, graph)
    if mismatch:
        print("⚠ parent_map 与 depends_on 有 %d 处不一致（以 depends_on 为准）"
              % len(mismatch))

    if args.rebuild_baseline:
        dbt_adapter.build_baseline(graph, results, args.db, attaches=attaches)
        print("基线已重建：target/baseline.json（列取自物理库，行数取自物理库）")

    # 变更事件在 SQLite 源库里（注入器写的那张 raw_change_events），
    # 不能默认用 duckdb：那边的 tools.get_recent_changes 是 sqlite3 实现
    default_events_db = attaches[0][1] if attaches else args.db
    events_db = args.ops_db or default_events_db
    if args.events:
        events = openlineage.load_events(args.events)
        state = openlineage.load_state(args.state)
        changes, state = openlineage.to_change_events(events, state)
        written = openlineage.store_events(events_db, changes)
        openlineage.save_state(args.state, state)
        print("OpenLineage 事件：%d 条 → 变更事件 %d 条"
              % (len(events), written))
        for change in changes[:5]:
            print("  · %s %s %s" % (change["table_name"],
                                    change["change_type"],
                                    change["column_name"] or ""))

    baseline = runner.load_baseline()
    if not baseline:
        print("⚠ 没有基线（target/baseline.json），跳过质量检查。"
              "先加 --rebuild-baseline 跑一次。")
        findings = []
    else:
        findings = quality.check(db_path=args.db, manifest=graph,
                                 baseline=baseline,
                                 statuses=results["results"],
                                 attaches=attaches)
    print("质量检查：%s" % quality.summarize(findings))

    report = heuristic.diagnose(graph, results, findings, db_path=events_db)
    _print_report(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


def _print_report(report):
    print("\n=== 分诊 ===")
    print("状态      :", report["status"])
    if report["status"] != "incident":
        return
    print("根因模型  :", report["root_cause_model"])
    event = report.get("root_cause_event") or {}
    if event:
        print("命中变更  : %s.%s %s" % (event.get("table_name"),
                                       event.get("column_name") or "-",
                                       event.get("change_type")))
    print("置信度    :", report["confidence"])
    print("影响面    : %d 个下游" % len(report["blast_radius"]))
    for name in report["blast_radius"]:
        print("            -", name)
    print("建议动作  :", report["action"])


if __name__ == "__main__":
    raise SystemExit(main())
