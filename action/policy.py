#白名单
#用 change_type 做映射（枚举 → 枚举），不解析自然语言
#action_key 是执行的唯一标识，格式 "<action_type>:<target>"

ACTION_RERUN = "rerun"
ACTION_RESTORE_RERUN = "restore_rerun"

KNOWN_ACTIONS = (ACTION_RERUN, ACTION_RESTORE_RERUN)

# 变更类型 → 推荐动作
ACTION_BY_CHANGE = {
    "drop_column": ACTION_RESTORE_RERUN,
    "null_spike": ACTION_RESTORE_RERUN,
    "row_drop": ACTION_RESTORE_RERUN,
    "truncate": ACTION_RESTORE_RERUN,
    "value_drift": ACTION_RESTORE_RERUN,
    "duplicate_rows": ACTION_RESTORE_RERUN,
}

RISK = {
    ACTION_RERUN: "low",
    ACTION_RESTORE_RERUN: "medium",
}

DESCRIPTION = {
    ACTION_RERUN: "按现有 SQL 重跑 pipeline（不修改源数据）",
    ACTION_RESTORE_RERUN: "按固定种子重建源表，再重跑 pipeline（会覆盖源表）",
}

def propose(report):
    """
    把分诊报告翻译成可执行动作。返回：
        {"action_type", "target", "action_key", "risk",
         "requires_approval", "description"}
    """
    if report.get("status") != "incident":
        raise ValueError("只有 incident 报告才能生成动作")

    target = report.get("root_cause_model") or ""
    if not target:
        raise ValueError("报告缺少 root_cause_model，无法生成动作")

    event = report.get("root_cause_event") or {}
    change_type = event.get("change_type")
    action_type = ACTION_BY_CHANGE.get(change_type, ACTION_RERUN)

    return {
        "action_type": action_type,
        "target": target,
        "action_key": "%s:%s" % (action_type, target),
        "risk": RISK[action_type],
        "requires_approval": True,
        "description": DESCRIPTION[action_type],
    }


def parse(action_key):
    """把 'restore_rerun:stg_products' 拆回 (action_type, target)。"""
    if not action_key or ":" not in action_key:
        raise ValueError("非法的 action_key：%r" % (action_key,))
    action_type, target = action_key.split(":", 1)
    if action_type not in KNOWN_ACTIONS:
        raise ValueError("不在白名单里的动作：%s" % action_type)
    if not target:
        raise ValueError("action_key 缺少 target")
    return action_type, target


def is_known(action_key):
    try:
        parse(action_key)
        return True
    except ValueError:
        return False