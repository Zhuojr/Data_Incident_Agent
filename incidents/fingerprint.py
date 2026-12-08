#故障指纹
import hashlib

FIELDS=("root_cause_model", "event_table", "change_type")

def fingerprint(report):
    #计算指纹
    event = report.get("root_cause_event") or {}
    parts = [
        report.get("root_cause_model") or "",
        event.get("table_name") or "",
        event.get("change_type") or "",
    ]
    raw = "|".join(parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]

def describe(report):
    """给人看的指纹描述，写进日志和事件详情里。"""
    event = report.get("root_cause_event") or {}
    return "%s | %s | %s" % (
        report.get("root_cause_model") or "-",
        event.get("table_name") or "-",
        event.get("change_type") or "-",
    )