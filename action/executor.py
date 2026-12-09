#幂等执行器

import json
import time
import uuid
import config
from action import approval, policy, repair
from incidents import store
from pipline import lineage, quality, runner


class ExecutionError(RuntimeError):
    pass


def execute(incident_id, approval_id, ops_db=None, db_path=None, actor="cli"):
    """
    执行一次修复。返回 execution dict。
    """
    ops_db = ops_db or config.OPS_DB_PATH
    db_path = db_path or config.DB_PATH

    incident = store.get_incident(incident_id, ops_db)
    if incident is None:
        raise ExecutionError("事件不存在：%s" % incident_id)

    current = approval.get(approval_id, ops_db)
    if current is None:
        raise ExecutionError("审批不存在：%s" % approval_id)
    if current["incident_id"] != incident_id:
        raise ExecutionError("审批不属于该事件")
    if current["status"] == "used":
        # 可能是同一动作的重复执行请求：下面用幂等键判断
        pass
    elif current["status"] != "approved":
        raise ExecutionError("审批状态是 %s，不能执行" % current["status"])

    idempotency_key = "%s:%s" % (incident_id, current["action_key"])
    existing = find_execution(idempotency_key, ops_db)
    if existing is not None:
        existing = dict(existing)
        existing["idempotent_replay"] = True
        return existing

    consumed = approval.consume(approval_id, ops_db)      # 未批准/过期会抛异常
    store.set_status(incident_id, "executing", ops_db)

    execution_id = "EXE-" + uuid.uuid4().hex[:8]
    started = _now()
    conn = store.connect(ops_db)
    try:
        conn.execute(
            "INSERT INTO executions (execution_id, incident_id,"
            " idempotency_key, action_key, status, started_at)"
            " VALUES (?,?,?,?,?,?)",
            (execution_id, incident_id, idempotency_key,
             consumed["action_key"], "running", started))
        conn.commit()
    finally:
        conn.close()

    try:
        result = _perform(consumed["action_key"], db_path)
        ok = result["failed"] == 0 and result["findings"] == 0
        result["verdict"] = "resolved" if ok else "still_broken"
        _finish(execution_id, "succeeded" if ok else "failed", result, ops_db)
        store.set_status(incident_id, "resolved" if ok else "open", ops_db)
    except Exception as exc:                            # noqa: BLE001
        _finish(execution_id, "failed",
                {"error": "%s: %s" % (type(exc).__name__, exc)}, ops_db)
        store.set_status(incident_id, "open", ops_db)
        raise ExecutionError("执行失败：%s" % exc) from exc

    return get_execution(execution_id, ops_db)

def _perform(action_key, db_path):
    action_type, target = policy.parse(action_key)

    if action_type == policy.ACTION_RESTORE_RERUN:
        repair.restore_sources(db_path)
    # ACTION_RERUN 不需要额外动作，直接重跑

    outcome = runner.run(db_path=db_path)
    manifest = lineage.load_manifest()
    baseline = runner.load_baseline()

    results = outcome["results"]
    failed_models = [name for name, item in results.items()
                     if item["status"] != "ok"]
    findings = quality.check(db_path=db_path, manifest=manifest,
                             baseline=baseline, statuses=results)

    return {
        "action": action_key,
        "target": target,
        "models_total": len(results),
        "failed": len(failed_models),
        "failed_models": failed_models,
        "findings": len(findings),
        "quality_summary": quality.summarize(findings),
        "quality_findings": findings,
        "elapsed_ms": sum(item.get("duration_ms", 0)
                          for item in results.values()),
    }
def find_execution(idempotency_key, ops_db=None):
    conn = store.connect(ops_db)
    try:
        row = conn.execute(
            "SELECT * FROM executions WHERE idempotency_key = ?",
            (idempotency_key,)).fetchone()
    finally:
        conn.close()
    return _decode(row) if row else None


def get_execution(execution_id, ops_db=None):
    conn = store.connect(ops_db)
    try:
        row = conn.execute("SELECT * FROM executions WHERE execution_id = ?",
                           (execution_id,)).fetchone()
    finally:
        conn.close()
    return _decode(row) if row else None


def list_executions(incident_id, ops_db=None):
    conn = store.connect(ops_db)
    try:
        rows = conn.execute(
            "SELECT * FROM executions WHERE incident_id = ? "
            "ORDER BY started_at DESC", (incident_id,)).fetchall()
    finally:
        conn.close()
    return [_decode(row) for row in rows]

def _finish(execution_id, status, result, ops_db):
    conn = store.connect(ops_db)
    try:
        conn.execute(
            "UPDATE executions SET status = ?, finished_at = ?, result = ? "
            "WHERE execution_id = ?",
            (status, _now(), json.dumps(result, ensure_ascii=False, default=str),
             execution_id))
        conn.commit()
    finally:
        conn.close()


def _decode(row):
    data = dict(row)
    raw = data.get("result")
    if raw:
        try:
            data["result"] = json.loads(raw)
        except ValueError:
            data["result"] = {"raw": raw}
    else:
        data["result"] = {}
    data["idempotent_replay"] = False
    return data

def _now():

    return time.strftime("%Y-%m-%d %H:%M:%S")