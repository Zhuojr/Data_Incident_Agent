#审批
import sqlite3
import time
import uuid

import config
from incidents import store as incidents_store


class ApprovalError(RuntimeError):
    pass

def request(incident_id, action_key, note="", ttl_minutes=None,
            db_path=None):
    """为某个故障申请一次审批。返回 approval dict。"""
    incident = incidents_store.get_incident(incident_id, db_path)
    if incident is None:
        raise ApprovalError("事件不存在：%s" % incident_id)
    if not incident["is_open"]:
        raise ApprovalError("事件状态是 %s，不能申请审批" % incident["status"])

    ttl = ttl_minutes if ttl_minutes is not None else config.APPROVAL_TTL_MINUTES
    now = _now()
    approval_id = "APR-" + uuid.uuid4().hex[:8]
    expires_at = _plus_minutes(now, ttl)

    conn = incidents_store.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO approvals (approval_id, incident_id, action_key,"
            " status, requested_at, expires_at, note)"
            " VALUES (?,?,?,?,?,?,?)",
            (approval_id, incident_id, action_key, "pending",
             now, expires_at, note))
        conn.commit()
    finally:
        conn.close()
    return get(approval_id, db_path)

def decide(approval_id, approved, approver="human", note="", db_path=None):

    current = get(approval_id, db_path)
    if current is None:
        raise ApprovalError("审批不存在：%s" % approval_id)

    if current["status"] not in ("pending", "approved", "rejected"):
        raise ApprovalError("审批已 %s，不能再决策" % current["status"])
    if current["status"] != "pending":
        return current                      # 幂等：已决策，直接返回

    new_status = "approved" if approved else "rejected"
    conn = incidents_store.connect(db_path)
    try:
        conn.execute(
            "UPDATE approvals SET status = ?, decided_at = ?,"
            " approver = ?, note = ? WHERE approval_id = ? AND status = 'pending'",
            (new_status, _now(), approver, note, approval_id))
        conn.commit()
    finally:
        conn.close()
    return get(approval_id, db_path)

def consume(approval_id, db_path=None):
    #消费审批
    current = get(approval_id, db_path)
    if current is None:
        raise ApprovalError("审批不存在：%s" % approval_id)
    if current["status"] == "used":
        raise ApprovalError("审批已被使用（%s）" % current["decided_at"])
    if current["status"] == "expired":
        raise ApprovalError("审批已过期（%s）" % current["expires_at"])
    if current["status"] != "approved":
        raise ApprovalError("审批状态是 %s，未批准" % current["status"])

    conn = incidents_store.connect(db_path)
    try:
        cursor = conn.execute(
            "UPDATE approvals SET status = 'used' "
            "WHERE approval_id = ? AND status = 'approved'",
            (approval_id,))
        conn.commit()
        if cursor.rowcount != 1:            # 并发兜底：被别人抢先用掉了
            raise ApprovalError("审批已被其它执行使用")
    finally:
        conn.close()
    return get(approval_id, db_path)

def get(approval_id, db_path=None):
    conn = incidents_store.connect(db_path)
    try:
        row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?",
                           (approval_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    data = dict(row)
    data["expired"] = _is_expired(data)
    if data["status"] == "pending" and data["expired"]:
        _mark_expired(approval_id, db_path)
        data["status"] = "expired"
    return data


def list_for_incident(incident_id, db_path=None):
    conn = incidents_store.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM approvals WHERE incident_id = ? "
            "ORDER BY requested_at DESC", (incident_id,)).fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        data = dict(row)
        data["expired"] = _is_expired(data)
        out.append(data)
    return out

def _mark_expired(approval_id, db_path=None):
    """惰性过期：等到有人读的时候才把 pending 改成 expired。"""
    conn = incidents_store.connect(db_path)
    try:
        conn.execute("UPDATE approvals SET status = 'expired' "
                     "WHERE approval_id = ? AND status = 'pending'",
                     (approval_id,))
        conn.commit()
    finally:
        conn.close()


def _is_expired(row):
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        return row["expires_at"] <= now
    except (KeyError, TypeError):
        return False


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _plus_minutes(now, minutes):
    import datetime
    base = datetime.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
    return (base + datetime.timedelta(minutes=minutes)).strftime(
        "%Y-%m-%d %H:%M:%S")

