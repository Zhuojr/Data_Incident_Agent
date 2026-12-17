import argparse
import json
import sqlite3

import config
from data import seed
from faluts import inject
from pipline import lineage, quality, runner
from triage import heuristic


def _print_run(outcome):
    print("%-22s %-8s %8s %8s" % ("模型", "状态", "行数", "耗时ms"))
    print("-" * 52)
    for name in outcome["order"]:
        result = outcome["results"][name]
        print("%-22s %-8s %8s %8s" % (
            name, result["status"], result["row_count"],
            result["duration_ms"]))


def cmd_build(args):
    counts = seed.build()
    print("[1/4] 源系统重建完成：%s" % ", ".join(
        "%s=%d" % (k, v) for k, v in sorted(counts.items())))
    outcome = runner.run()
    print("[2/4] pipeline 运行完成")
    _print_run(outcome)
    manifest = lineage.load_manifest()
    baseline = runner.write_baseline(outcome["results"])
    print("[3/4] 基线已写入 %s（%d 个模型）"
          % (config.BASELINE_PATH, len(baseline)))
    findings = quality.check(manifest=manifest, baseline=baseline,
                             statuses=outcome["results"])
    print("[4/4] 质量检查：%s" % quality.summarize(findings))
    if findings:
        for finding in findings:
            print("   ! %-22s %-16s %s" % (
                finding["model"], finding["check"], finding["detail"]))
    return 0


def cmd_incident(args):
    print("=== 1. 重建源系统并跑一次干净的 pipeline（用来取基线）===")
    seed.build()
    clean = runner.run(write=False)
    baseline = runner.write_baseline(clean["results"])
    ok_count = len([r for r in clean["results"].values() if r["status"] == "ok"])
    print("    正常：%d/%d 个模型" % (ok_count, len(clean["results"])))

    print("\n=== 2. 注入故障：%s ===" % args.fault)
    conn = sqlite3.connect(config.DB_PATH)
    event = inject.apply(conn, args.fault, table=args.table, column=args.column)
    conn.close()
    print("    %s  %s.%s  %s" % (
        event["change_type"], event["table_name"],
        event["column_name"] or "-", event["detail"]))

    print("\n=== 3. 重跑 pipeline ===")
    broken = runner.run()
    _print_run(broken)
    manifest = lineage.load_manifest()
    findings = quality.check(manifest=manifest, baseline=baseline,
                             statuses=broken["results"])
    print("\n质量检查：%s" % quality.summarize(findings))
    for finding in findings:
        print("   ! %-22s %-16s %s" % (
            finding["model"], finding["check"], finding["detail"]))

    print("\n=== 4. 分诊 ===")
    engine = getattr(args, "engine", "rules")
    if engine == "llm":
        from triage import agent
        report = agent.diagnose(manifest, broken, findings)
    elif engine == "langchain":
        from triage import agent_lc
        report = agent_lc.diagnose(manifest, broken, findings)
    else:
        report = heuristic.diagnose(manifest, broken, findings)
    _print_report(report)
    if report.get("engine") in ("llm", "langchain"):
        print("步数        : %s 轮决策" % report.get("steps"))
        print("token       : %s" % (report.get("usage") or {}).get(
            "total_tokens", 0))
    if args.json:
        print("\n" + json.dumps(report, ensure_ascii=False, indent=1))
    return 0


def _print_report(report):
    print("状态        : %s" % report["status"])
    if report["status"] == "no_incident":
        return
    print("根因模型    : %s" % report["root_cause_model"])
    event = report["root_cause_event"]
    if event:
        print("命中变更    : %s.%s %s" % (
            event["table_name"], event["column_name"] or "-",
            event["change_type"]))
    else:
        print("命中变更    : （未找到匹配的上游变更）")
    print("置信度      : %s" % report["confidence"])
    print("影响面      : %d 个下游模型" % len(report["blast_radius"]))
    for name in report["blast_radius"]:
        print("              - %s" % name)
    print("建议动作    : %s" % report["action"])
    print("证据链      :")
    for index, item in enumerate(report["evidence"], 1):
        print("              %d. %s" % (index, item))


def cmd_faults(args):
    print("可注入的故障：")
    for kind in inject.list_faults():
        default = inject.DEFAULTS[kind]
        print("  %-16s %-18s %s" % (
            kind, default["table"], inject.DESCRIPTIONS[kind]))
    return 0


def cmd_eval(args):
    from eval import run_eval
    return run_eval.main(verbose=not args.quiet,
                         engine=getattr(args, "engine", "rules"))


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "ops":
        from action.ops_cli import main as ops_main
        return ops_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "dbt":
        from dbt_cli import main as dbt_main
        return dbt_main(sys.argv[2:])

    parser = argparse.ArgumentParser(
        description="数据链路故障分诊 Agent（MVP）")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("build", help="重建源系统 + 运行 + 存基线")

    incident = sub.add_parser("incident", help="注入一种故障并分诊")
    incident.add_argument("--fault", default="drop_column",
                          choices=inject.list_faults())
    incident.add_argument("--table", default=None)
    incident.add_argument("--column", default=None)
    incident.add_argument("--engine", default="rules",
                          choices=["rules", "llm", "langchain"],
                          help="rules=规则基线, llm=M2 手写循环, "
                               "langchain=M2.5 框架版（后两者需要 API Key）")
    incident.add_argument("--json", action="store_true", help="额外打印 JSON")

    sub.add_parser("faults", help="列出故障类型")

    evaluate = sub.add_parser("eval", help="跑 12 个场景评测")
    evaluate.add_argument("--quiet", action="store_true")
    evaluate.add_argument("--engine", default="rules",
                          choices=["rules", "llm", "langchain", "both"],
                          help="单引擎：rules/llm/langchain；both=rules+llm 消融")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 0

    handlers = {
        "build": cmd_build,
        "incident": cmd_incident,
        "faults": cmd_faults,
        "eval": cmd_eval,
    }
    return handlers[args.command](args) or 0


if __name__ == "__main__":
    raise SystemExit(main())
