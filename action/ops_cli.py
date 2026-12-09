"""
ops 子命令：把 M1/M2 的信号 + M3 的审批执行串成一条命令线

    python main.py ops triage --fault drop_column   注入 → 分诊 → 登记 → 申请审批
    python main.py ops list                         待处理事件
    python main.py ops show INC-xxxx                事件详情（含审批与执行）
    python main.py ops approve APR-xxxx             批准
    python main.py ops reject  APR-xxxx             驳回
    python main.py ops execute APR-xxxx             执行（幂等）
"""

import argparse
import json
import sqlite3

import config
from action import approval, executor, policy
from data import seed
from faluts import inject
from incidents import store
from pipline import lineage, quality, runner
from triage import heuristic

def main(argv=None):
    parser = argparse.ArgumentParser(prog="main.py ops", description="执行层")
    sub = parser.add_subparsers(dest="action")

    triage = sub.add_parser("triage", help="注入故障 → 分诊 → 登记 → 申请审批")
    triage.add_argument("--fault", default="drop_column",
                        choices=inject.list_faults())
    triage.add_argument("--table", default=None)
    triage.add_argument("--column", default=None)

    sub.add_parser("list", help="列出事件")
    show = sub.add_parser("show", help="事件详情")
    show.add_argument("incident_id")

    approve = sub.add_parser("approve", help="批准")
    approve.add_argument("approval_id")
    approve.add_argument("--approver", default="human")
    approve.add_argument("--note", default="")

    reject = sub.add_parser("reject", help="驳回")
    reject.add_argument("approval_id")
    reject.add_argument("--approver", default="human")
    reject.add_argument("--note", default="")

    run = sub.add_parser("execute", help="执行（幂等）")
    run.add_argument("approval_id")

    args = parser.parse_args(argv or [])
    if not args.action:
        parser.print_help()
        return 0

    handlers = {"triage": _triage, "list": _list, "show": _show,
                "approve": _approve, "reject": _reject, "execute": _execute}
    return handlers[args.action](args) or 0


def _triage(args):
    seed.build()
    clean = runner.run(write=False)
    baseline = runner.write_baseline(clean["results"])

    conn = sqlite3.connect(config.DB_PATH)
    event = inject.apply(conn, args.fault, table=args.table, column=args.column)
    conn.close()
    print("注入故障：%s  %s.%s" % (event["change_type"], event["table_name"],
                                 event["column_name"] or "-"))

    outcome = runner.run()
    manifest = lineage.load_manifest()
    findings = quality.check(manifest=manifest, baseline=baseline,
                             statuses=outcome["results"])
    report = heuristic.diagnose(manifest, outcome, findings)
    if report["status"] != "incident":
        print("没有识别出故障，不登记")
        return 0

    action = policy.propose(report)
    record = store.record_incident(report, action_key=action["action_key"])
    incident = record["incident"]
    print("事件      ：%s（deduped=%s，alert_count=%d，status=%s）" % (
        incident["incident_id"], record["deduped"],
        incident["alert_count"], incident["status"]))
    print("根因      ：%s / %s" % (incident["root_cause_model"],
                                 incident["change_type"]))
    print("建议动作  ：%s（风险 %s）" % (action["action_key"], action["risk"]))

    if record["deduped"] and incident["status"] != "open":
        print("重复告警，不重复申请审批")
        return 0

    apr = approval.request(incident["incident_id"], action["action_key"],
                           note="auto from triage")
    print("审批申请  ：%s（%s，过期 %s）" % (
        apr["approval_id"], apr["status"], apr["expires_at"]))
    print("\n下一步： python main.py ops approve %s" % apr["approval_id"])
    return 0

def _list(args):
    rows = store.list_incidents()
    if not rows:
        print("没有事件")
        return 0
    print("%-14s %-8s %-5s %-22s %-18s %s" % (
        "事件", "状态", "次数", "根因模型", "变更类型", "动作"))
    for row in rows:
        print("%-14s %-8s %-5d %-22s %-18s %s" % (
            row["incident_id"], row["status"], row["alert_count"],
            row["root_cause_model"] or "-", row["change_type"] or "-",
            row["action_key"] or "-"))
    return 0


def _show(args):
    incident = store.get_incident(args.incident_id)
    if incident is None:
        print("事件不存在：%s" % args.incident_id)
        return 1
    print(json.dumps(incident, ensure_ascii=False, indent=1))

    approvals = approval.list_for_incident(args.incident_id)
    print("\n审批：")
    for item in approvals:
        print("  %s  %-9s %s  approver=%s" % (
            item["approval_id"], item["status"], item["action_key"],
            item["approver"] or "-"))

    executions = executor.list_executions(args.incident_id)
    print("\n执行：")
    for item in executions:
        print("  %s  %-9s %s" % (item["execution_id"], item["status"],
                                 item["idempotency_key"]))
    return 0


def _approve(args):
    apr = approval.decide(args.approval_id, True, approver=args.approver,
                          note=args.note)
    print("审批 %s → %s（by %s）" % (apr["approval_id"], apr["status"],
                                    apr["approver"]))
    print("\n下一步： python main.py ops execute %s" % apr["approval_id"])
    return 0


def _reject(args):
    apr = approval.decide(args.approval_id, False, approver=args.approver,
                          note=args.note)
    print("审批 %s → %s（by %s）" % (apr["approval_id"], apr["status"],
                                    apr["approver"]))
    return 0


def _execute(args):
    apr = approval.get(args.approval_id)
    if apr is None:
        print("审批不存在：%s" % args.approval_id)
        return 1

    try:
        result = executor.execute(apr["incident_id"], args.approval_id)
    except executor.ExecutionError as exc:
        print("执行失败：%s" % exc)
        return 1

    payload = result.get("result") or {}
    print("执行      ：%s（%s）" % (result["execution_id"], result["status"]))
    if result["idempotent_replay"]:
        print("提示      ：这是重复执行请求，直接返回上次结果，没有重跑")
    print("动作      ：%s" % result["action_key"])
    print("重跑模型  ：%s 个，失败 %s 个" % (
        payload.get("models_total", "-"), payload.get("failed", "-")))
    print("质量检查  ：%s" % payload.get("quality_summary", "-"))
    print("结论      ：%s" % payload.get("verdict", "-"))

    return 0
