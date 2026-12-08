#故障事件存储

import json
import sqlite3
import time
import uuid

import config
from incidents import fingerprint as fp_module

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    incident_id      TEXT PRIMARY KEY,
    fingerprint      TEXT NOT NULL UNIQUE,
    status           TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    root_cause_model TEXT,
    event_table      TEXT,
    change_type      TEXT,
    confidence       TEXT,
    blast_radius     TEXT,
    action           TEXT,
    action_key       TEXT,
    evidence         TEXT,
    alert_count      INTEGER NOT NULL DEFAULT 1,
    last_seen_at     TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id  TEXT PRIMARY KEY,
    incident_id  TEXT NOT NULL,
    action_key   TEXT NOT NULL,
    status       TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    decided_at   TEXT,
    approver     TEXT,
    note         TEXT
);

CREATE TABLE IF NOT EXISTS executions (
    execution_id    TEXT PRIMARY KEY,
    incident_id     TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    action_key      TEXT NOT NULL,
    status          TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    result          TEXT
);
"""

JSON_FIELDS = ("blast_radius", "evidence")

def connect(db_path=None):
    path = db_path or config.OPS_DB_PATH
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)          # 全部 IF NOT EXISTS，可重复执行
    return conn


def init(db_path=None):
    conn = connect(db_path)
    conn.close()

def record_incident(report, action_key=None, db_path=None,
                    window_minutes=None):
    if report.get("status") != "incident":
        raise ValueError("只有 incident 报告才能登记，当前 status=%s"
                         % report.get("status"))

    window = (window_minutes if window_minutes is not None
              else config.FINGERPRINT_WINDOW_MINUTES)
    fingerprint = fp_module.fingerprint(report)
    now = _now()

    conn = connect(db_path)

    try:
        row = conn.execute(
            "SELECT * FROM incidents WHERE fingerprint = ?",
            (fingerprint,)).fetchone()

        if row is not None:
            within_window = _within(row["last_seen_at"] or row["updated_at"],
                                    now, window)
            new_status = row["status"]
            if row["status"] == "resolved":
                new_status = "open"  # 复发：重开

            conn.execute(
                "UPDATE incidents SET alert_count = alert_count + 1, "
                "updated_at = ?, last_seen_at = ?, status = ? "
                "WHERE incident_id = ?",
                (now, now, new_status, row["incident_id"]))
            conn.commit()

            return {"incident": get_incident(row["incident_id"], db_path),
                    "deduped": True,
                    "window_expired": not within_window}

        incident_id = "INC-" + uuid.uuid4().hex[:8]
        event = report.get("root_cause_event") or {}

        conn.execute(
            "INSERT INTO incidents (incident_id, fingerprint, status,"
            " created_at, updated_at, root_cause_model, event_table,"
            " change_type, confidence, blast_radius, action, action_key,"
            " evidence, alert_count, last_seen_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (incident_id, fingerprint, "open", now, now,
             report.get("root_cause_model"),
             event.get("table_name"), event.get("change_type"),
             report.get("confidence"),
             _dumps(report.get("blast_radius") or []),
             report.get("action") or "",
             action_key or "",
             _dumps(report.get("evidence") or []),
             1, now))

        conn.commit()
        return {"incident": get_incident(incident_id, db_path),
                "deduped": False,
                "window_expired": False}
    finally:
        conn.close()

def get_incident(incident_id, db_path=None):
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM incidents WHERE incident_id = ?",
                           (incident_id,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def find_by_fingerprint(fingerprint, db_path=None):
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM incidents WHERE fingerprint = ?",
                           (fingerprint,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()

def list_incidents(status=None, limit=20, db_path=None):
    conn = connect(db_path)
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM incidents WHERE status = ? "
                "ORDER BY updated_at DESC LIMIT ?",
                (status, int(limit))).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM incidents ORDER BY updated_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [_row_to_dict(row) for row in rows]
    finally:
        conn.close()


def set_status(incident_id, status, db_path=None):
    conn = connect(db_path)
    try:
        conn.execute("UPDATE incidents SET status = ?, updated_at = ? "
                     "WHERE incident_id = ?", (status, _now(), incident_id))
        conn.commit()
    finally:
        conn.close()
    return get_incident(incident_id, db_path)

#tools
def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _within(last_seen, now, minutes):
    """last_seen 是否落在 now 之前的 minutes 分钟内。"""
    import datetime
    try:
        a = datetime.datetime.strptime(last_seen, "%Y-%m-%d %H:%M:%S")
        b = datetime.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return False
    return (b - a).total_seconds() <= minutes * 60


def _dumps(value):
    return json.dumps(value, ensure_ascii=False)


def _loads(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def _row_to_dict(row):
    data = dict(row)
    for field in JSON_FIELDS:
        data[field] = _loads(data.get(field), [])
    data["is_open"] = data["status"] in ("open", "acked", "executing")
    return data