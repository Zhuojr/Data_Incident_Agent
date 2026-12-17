import sqlite3
import time

import config
from data import seed
from faluts import inject
from pipline import lineage, quality, runner
from triage import heuristic, llm_client

from eval import cases

def run_case(case,engine="rules",chat_fn=None,max_steps=None):
    """执行一个场景，返回 (分诊报告, 分诊耗时ms, 本次运行结果)。"""
    seed.build()
    clean = runner.run(write=False)
    baseline = runner.write_baseline(clean["results"])

    conn = sqlite3.connect(config.DB_PATH)
    _inject_noise(conn)
    if case["fault"]:
        inject.apply(conn, case["fault"]["kind"],
                     table=case["fault"].get("table"),
                     column=case["fault"].get("column"))
    conn.close()

    started = time.time()
    outcome = runner.run()
    manifest = lineage.load_manifest()
    findings = quality.check(manifest=manifest, baseline=baseline,
                             statuses=outcome["results"])

    if engine == "llm":
        from triage import agent
        report = agent.diagnose(manifest, outcome, findings, chat_fn=chat_fn)
    elif engine == "langchain":
        from triage import agent_lc
        report = agent_lc.diagnose(manifest, outcome, findings)
    else:
        report = heuristic.diagnose(manifest, outcome, findings)
    elapsed_ms = int((time.time() - started) * 1000)
    return report, elapsed_ms, outcome


# 干扰事件：真实夜班里同一天有十几条变更，其中一条还跟故障"同类型"。
NOISE_EVENTS = [
    ("raw_products", "add_column", "weight",
     "上游新增 weight 字段（与本次故障无关）"),
    ("raw_customers", "drop_column", "gender",
     "上游删除 gender 字段（同类型干扰项）"),
    ("raw_orders", "backfill", None, "上游回补历史分区（无结构变更）"),
]


def _inject_noise(conn):
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for table, change_type, column, detail in NOISE_EVENTS:
        conn.execute(
            "INSERT INTO raw_change_events "
            "(event_time, table_name, change_type, column_name, detail) "
            "VALUES (?,?,?,?,?)",
            (now, table, change_type, column, detail))
    conn.commit()


def score(case, report):
    expect = case["expect"]
    result = {"id": case["id"], "kind": (case["fault"] or {}).get("kind"),
              "expect": expect, "got": report}

    if expect["status"] == "no_incident":
        ok = report["status"] == "no_incident"
        result.update({"ok": ok, "jaccard": 1.0 if ok else 0.0,
                       "reason": "" if ok else "干净场景被误判成故障"})
        return result

    if report["status"] != "incident":
        result.update({"ok": False, "jaccard": 0.0, "reason": "没有识别出故障"})
        return result

    event = report.get("root_cause_event") or {}
    model_ok = report.get("root_cause_model") == expect["model"]
    event_ok = (event.get("table_name") == expect["event_table"] and
                event.get("change_type") == expect["change_type"])

    got_blast = set(report.get("blast_radius") or [])
    want_blast = set(expect["blast"])
    union = got_blast | want_blast
    jaccard = float(len(got_blast & want_blast)) / len(union) if union else 1.0

    reasons = []
    if not model_ok:
        reasons.append("根因模型 %s≠%s" % (
            report.get("root_cause_model"), expect["model"]))
    if not event_ok:
        reasons.append("变更事件 %s.%s≠%s.%s" % (
            event.get("table_name"), event.get("change_type"),
            expect["event_table"], expect["change_type"]))
    if jaccard < 1.0:
        missing = sorted(want_blast - got_blast)
        extra = sorted(got_blast - want_blast)
        reasons.append("影响面 Jaccard=%.2f 漏:%s 多:%s" % (
            jaccard, missing, extra))

    result.update({"ok": model_ok and event_ok, "jaccard": jaccard,
                   "reason": "；".join(reasons)})
    return result

def score(case,report):
    expect = case["expect"]
    result = {"id": case["id"], "kind": (case["fault"] or {}).get("kind"),
              "expect": expect, "got": report}

    if expect["status"] == "no_incident":
        ok = report["status"] == "no_incident"
        result.update({"ok": ok, "jaccard": 1.0 if ok else 0.0,
                       "reason": "" if ok else "干净场景被误判成故障"})
        return result

    if report["status"] != "incident":
        result.update({"ok": False, "jaccard": 0.0,
                       "reason": "没有识别出故障（status=%s）"
                                 % report["status"]})
        return result

    event = report.get("root_cause_event") or {}
    model_ok = report.get("root_cause_model") == expect["model"]
    event_ok = (event.get("table_name") == expect["event_table"] and
                event.get("change_type") == expect["change_type"])

    got_blast = set(report.get("blast_radius") or [])
    want_blast = set(expect["blast"])
    union = got_blast | want_blast
    jaccard = float(len(got_blast & want_blast)) / len(union) if union else 1.0

    reasons = []
    if not model_ok:
        reasons.append("根因模型 %s≠%s" % (
            report.get("root_cause_model"), expect["model"]))
    if not event_ok:
        reasons.append("变更事件 %s.%s≠%s.%s" % (
            event.get("table_name"), event.get("change_type"),
            expect["event_table"], expect["change_type"]))
    if jaccard < 1.0:
        missing = sorted(want_blast - got_blast)
        extra = sorted(got_blast - want_blast)
        reasons.append("影响面 Jaccard=%.2f 漏:%s 多:%s" % (
            jaccard, missing, extra))

    result.update({"ok": model_ok and event_ok, "jaccard": jaccard,
                   "reason": "；".join(reasons)})
    return result


def _run_engine(engine, verbose=True):
    rows = []
    for case in cases.CASES:
        try:
            report, elapsed_ms, _outcome = run_case(case, engine=engine)
            result = score(case, report)
        except Exception as exc:                          # noqa: BLE001
            report, elapsed_ms = {}, 0
            result = {"id": case["id"],
                      "kind": (case["fault"] or {}).get("kind"),
                      "ok": False, "jaccard": 0.0,
                      "reason": "执行异常 %s: %s" % (type(exc).__name__, exc),
                      "expect": case["expect"], "got": {}}
        result["elapsed_ms"] = elapsed_ms
        result["tokens"] = ((result.get("got") or {}).get("usage") or {}) \
            .get("total_tokens", 0)
        rows.append(result)

        if verbose:
            flag = "PASS" if result["ok"] else "FAIL"
            print("  %s  %-4s %-15s %5.2f  %6dms  %s" % (
                flag, result["id"], result.get("kind") or "clean",
                result["jaccard"], elapsed_ms, result.get("reason", "")))
    return rows

def _print_summary(engine, metrics):
    label = {"rules": "规则基线 M1",
             "llm": "LLM 分诊 M2",
             "langchain": "LangChain M2.5"}.get(engine, engine)
    print("")
    print("=" * 68)
    print("评测报告（%s）" % label)
    print("=" * 68)
    print("  场景数            %d" % metrics["total"])
    print("  根因命中（严格）  %d/%d  %.1f%%" % (
        metrics["hits"], metrics["total"], metrics["accuracy"]))
    print("  影响面平均 Jaccard %.3f" % metrics["jaccard"])
    print("  干净场景误报      %d/%d" % (
        metrics["false_positives"], metrics["clean_total"]))
    print("  平均分诊耗时      %.0f ms" % metrics["avg_ms"])
    if engine in ("llm", "langchain"):
        print("  token 消耗        %d" % metrics["tokens"])
    if metrics["failed"]:
        print("\n  未通过：")
        for row in metrics["failed"]:
            print("    %-4s %s" % (row["id"], row.get("reason", "")))


def _print_comparison(summaries):
    print("")
    print("=" * 68)
    print("消融对比：规则 vs LLM")
    print("=" * 68)
    print("  %-8s %-14s %-10s %-8s %-10s %s" % (
        "引擎", "根因命中", "Jaccard", "误报", "平均耗时", "tokens"))
    for engine in ("rules", "llm"):
        m = summaries[engine]
        print("  %-8s %-14s %-10.3f %-8s %-10.0f %d" % (
            "规则" if engine == "rules" else "LLM",
            "%d/%d (%.0f%%)" % (m["hits"], m["total"], m["accuracy"]),
            m["jaccard"],
            "%d/%d" % (m["false_positives"], m["clean_total"]),
            m["avg_ms"], m["tokens"]))

    delta = summaries["llm"]["hits"] - summaries["rules"]["hits"]
    print("\n  根因命中变化：%+d 题" % delta)
    both_fail = set(r["id"] for r in summaries["rules"]["failed"]) & \
        set(r["id"] for r in summaries["llm"]["failed"])
    only_llm = set(r["id"] for r in summaries["rules"]["failed"]) - \
        set(r["id"] for r in summaries["llm"]["failed"])
    only_rules = set(r["id"] for r in summaries["llm"]["failed"]) - \
        set(r["id"] for r in summaries["rules"]["failed"])
    print("  只有 LLM 错：%s" % (sorted(only_rules) or "无"))
    print("  只有规则错：%s" % (sorted(only_llm) or "无"))
    print("  都错：%s" % (sorted(both_fail) or "无"))

def _metrics(rows):
    total = len(rows)
    hits = len([r for r in rows if r["ok"]])
    clean = [r for r in rows if r.get("kind") is None]
    false_positives = [r for r in clean if not r["ok"]]
    return {
        "total": total,
        "hits": hits,
        "accuracy": 100.0 * hits / total if total else 0.0,
        "jaccard": (sum(r["jaccard"] for r in rows) / total) if total else 0.0,
        "false_positives": len(false_positives),
        "clean_total": len(clean),
        "avg_ms": (sum(r["elapsed_ms"] for r in rows) / total) if total else 0.0,
        "tokens": sum(r["tokens"] for r in rows),
        "failed": [r for r in rows if not r["ok"]],
    }


def main(verbose=True, engine="rules"):
    if engine in ("llm", "langchain", "both") and not llm_client.is_configured():
        print("✗ 未配置 API Key，LLM 分诊跑不了。")
        print("  PowerShell: $env:CHATBI_API_KEY=\"sk-xxx\"")
        print("  规则基线不受影响：python main.py eval --engine rules")
        return 2

    engines = ["rules", "llm"] if engine == "both" else [engine]
    started = time.time()
    summaries = {}

    for current in engines:
        print("\n[%s] 开始评测 12 个场景 …" % current)
        rows = _run_engine(current, verbose)
        summaries[current] = _metrics(rows)
        _print_summary(current, summaries[current])

    if engine == "both":
        _print_comparison(summaries)

    wall = time.time() - started
    print("\n  端到端总耗时      %.1f s" % wall)

    failed = summaries[engines[-1]]["failed"]
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
