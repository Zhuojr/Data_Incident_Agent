import re
from pipline import lineage
from triage import tools

# 信号 → 可能的上游变更类型（按优先级）
SIGNAL_CHANGES = {
    "no_such_column": ["drop_column"],
    "syntax_error": ["drop_column", "type_change"],
    "null_rate": ["null_spike"],
    "row_count_drop": ["row_drop", "truncate"],
    "row_count_spike": ["duplicate_rows"],
    "empty_table": ["truncate", "value_drift", "row_drop"],
    "column_missing": ["drop_column"],
}

ACTIONS = {
    "drop_column": "回滚上游表结构变更，修正 {model} 的字段引用后重跑它和下游 {n} 个模型",
    "null_spike": "排查上游 join key 生成逻辑，回补数据后重跑 {model} 及下游 {n} 个模型",
    "row_drop": "检查上游抽取任务（增量水位 / 过滤条件），补数后重跑 {model} 及下游 {n} 个模型",
    "truncate": "确认上游清空原因并恢复数据，再重跑 {model} 及下游 {n} 个模型",
    "value_drift": "对齐上游枚举值映射（大小写 / 字典），修好 {model} 的过滤条件后重跑下游 {n} 个模型",
    "duplicate_rows": "上游重复推送，先去重再重跑 {model} 及下游 {n} 个模型",
    None: "人工介入：先看 {model} 的 SQL 和上游数据，暂不要重跑下游",
}


def diagnose(manifest, run_results, findings, db_path=None):
    """
    返回分诊报告：
        {"status", "root_cause_model", "root_cause_event", "confidence",
         "blast_radius", "action", "evidence"}
    """
    db_path = db_path
    incident = tools.get_incident(run_results, findings)

    if incident["healthy"]:
        return {
            "status": "no_incident",
            "root_cause_model": None,
            "root_cause_event": None,
            "confidence": "high",
            "blast_radius": [],
            "action": "无需处理",
            "evidence": ["pipeline 全部成功，质量检查无异常"],
        }

    evidence = []
    anchor = incident["first_failed"]
    signals = []

    if anchor:
        error = (incident["errors"].get(anchor) or "").lower()
        evidence.append("首个失败模型：%s（%s）"
                        % (anchor, incident["errors"].get(anchor)))
        if ("no such column" in error
                or "referenced column" in error
                or "not found in from clause" in error):
            signals.append("no_such_column")
        elif "syntax error" in error:
            signals.append("syntax_error")
        else:
            signals.append("unknown_error")
    else:
        anchor = _first_finding_model(manifest, findings)
        evidence.append("无模型报错，但发现质量异常（首个：%s）" % anchor)
        for finding in tools.get_quality_findings(findings, anchor):
            evidence.append("质量检查 %s：%s" % (finding["check"], finding["detail"]))
            signals.append(finding["check"])

    if incident["blocked"]:
        evidence.append("被阻塞的下游：%s" % ", ".join(incident["blocked"]))

    # ---- 用变更事件定位根表 ----
    direct = set(lineage.direct_raws(manifest, anchor))
    raws = lineage.upstream_raws(manifest, anchor)
    events = tools.get_recent_changes(db_path, raws)

    allowed = []
    for signal in signals:
        for change in SIGNAL_CHANGES.get(signal, []):
            if change not in allowed:
                allowed.append(change)

    column_hint = _column_from_error(incident["errors"].get(anchor) or "")
    matched = _pick_event(events, allowed, direct, set(raws), column_hint)

    blast = lineage.downstream(manifest, anchor)
    action_template = ACTIONS.get(matched["change_type"] if matched else None)
    action = action_template.format(model=anchor, n=len(blast))

    if matched:
        confidence = "high" if incident["first_failed"] else "medium"
        evidence.append("命中上游变更：%s.%s %s（%s）" % (
            matched["table_name"],
            matched["column_name"] or "-",
            matched["change_type"],
            matched["detail"]))
    else:
        confidence = "low"
        evidence.append("最近 %d 天内上游没有匹配的变更事件，按拓扑最早失败点推断"
                        % 7)

    return {
        "status": "incident",
        "root_cause_model": anchor,
        "root_cause_event": matched,
        "confidence": confidence,
        "blast_radius": blast,
        "action": action,
        "evidence": evidence[:8],
    }


def _first_finding_model(manifest, findings):
    """取拓扑顺序上最早出现质量异常的模型。"""
    problematic = set(f["model"] for f in findings)
    for name in manifest.get("order", []):
        if name in problematic:
            return name
    return findings[0]["model"] if findings else None


def _column_from_error(error):
    """从报错里抠出列名，用于和变更事件的列对齐。
    兼容两种文案：
        SQLite:     no such column: cost_price
        dbt/DuckDB: Referenced column "cost_price" not found in FROM clause!
    """
    error = error or ""
    match = (re.search(r"no such column:\s*([A-Za-z0-9_]+)", error)
             or re.search(r'referenced column "([A-Za-z0-9_]+)"', error,
                          re.IGNORECASE))
    return match.group(1) if match else None


def _pick_event(events, allowed, direct_raws, all_raws, column_hint):
    """
    在候选变更事件里挑最像根因的那一条。

   只按"类型匹配"会挑错表。所以打分：
        +2 变更落在 anchor 的直接上游表（比隔着两层的更像根因）
        +1 变更落在更远的源表
        +2 变更的列名和报错里的列名一致
    """
    best, best_score = None, 0
    for event in events:
        if event["change_type"] not in allowed:
            continue
        score = 0
        if event["table_name"] in direct_raws:
            score += 2
        elif event["table_name"] in all_raws:
            score += 1
        if column_hint and event.get("column_name") == column_hint:
            score += 2
        if score > best_score:
            best, best_score = event, score
    return best
