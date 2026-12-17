import config
from pipline import warehouse

#关键列：这些列出现空值基本一定是上游出问题
NULL_CHECK_COLUMNS = {
    "stg_orders": ["customer_id"],
    "stg_order_items": ["order_id", "product_id"],
    "int_customer_orders": ["customer_id"],
    "fct_order_lines": ["order_id"],
}

SEVERITY = {
    "empty_table": "high",
    "row_count_drop": "high",
    "row_count_spike": "medium",
    "column_missing": "high",
    "null_rate": "medium",
}

def check(db_path=None,manifest=None,baseline=None,statuses=None,attaches=None):
    """
      返回 findings 列表，按拓扑顺序排列。

      statuses: {"模型": {"status": "ok"/"failed"/"blocked"}}
      只检查真正跑成功的模型（失败/阻塞的模型没有产出新数据，检查它们只会制造噪音）

      db_path 可以是 SQLite 也可以是 DuckDB——由 warehouse 按文件魔数分派。
      manifest 里的 relation 字段（dbt 的 relation_name）用于定位物理表。
      """

    db_path=db_path or config.DB_PATH
    if manifest is None or baseline is None:
        raise ValueError("check() 需要 manifest 和 baseline")

    findings = []
    models = manifest["models"]

    try:
        _kind, conn = warehouse.connect(db_path, read_only=True,
                                        attaches=attaches)
    except RuntimeError:
        raise
    error = warehouse.errors_of(conn)

    try:
        for name in manifest.get("order",[]):
            meta = models.get(name, {})
            base = baseline.get(name)
            if base is None:
                continue

            if statuses is not None and \
                    statuses.get(name, {}).get("status") != "ok":
                continue

            relation = meta.get("relation") or name
            rows = _count(conn, relation)
            base_rows = base.get("row_count", 0)

            if rows == 0 and base_rows > 0:
                findings.append(_finding(name, "empty_table",
                                         "模型为空（基线 %d 行），下游全部不可信" % base_rows))
                continue

            if base_rows >= 20 and rows < base_rows * config.ROW_COUNT_DROP_RATIO:
                findings.append(_finding(
                    name, "row_count_drop",
                    "行数 %d，基线 %d（下降 %.0f%%）" % (
                        rows, base_rows,
                        (1 - float(rows) / base_rows) * 100)))

            if base_rows >= 20 and rows > base_rows * config.ROW_COUNT_SPIKE_RATIO:
                findings.append(_finding(
                    name, "row_count_spike",
                    "行数 %d，基线 %d（上涨 %.0f%%，疑似重复）" % (
                        rows, base_rows,
                        (float(rows) / base_rows - 1) * 100)))

            current_columns = set(meta.get("columns", []))
            missing = [c for c in base.get("columns", [])
                       if c not in current_columns]

            if missing:
                findings.append(_finding(
                    name, "column_missing",
                    "缺失列：%s" % ", ".join(missing)))

            for column in NULL_CHECK_COLUMNS.get(name, []):
                if rows == 0 or column not in current_columns:
                    continue
                try:
                    nulls = conn.execute(
                        "SELECT SUM(CASE WHEN %s IS NULL THEN 1 ELSE 0 END) "
                        "FROM %s" % (warehouse.quote(column),
                                     warehouse.relation_sql(relation))
                    ).fetchone()[0] or 0
                except error:
                    continue
                rate = float(nulls) / rows
                if rate > config.NULL_RATE_LIMIT:
                    findings.append(_finding(
                        name, "null_rate",
                        "%s 空值率 %.1f%%（%d/%d）" % (
                            column, rate * 100, nulls, rows)))


    finally:
       conn.close()
    return findings

def _count(conn, relation):
    try:
        return warehouse.count_rows(conn, relation)
    except warehouse.errors_of(conn):
        return 0


def _finding(model, check_name, detail):
    return {
        "model": model,
        "check": check_name,
        "severity": SEVERITY.get(check_name, "medium"),
        "detail": detail,
    }


def summarize(findings):
    """给分诊报告用的一行摘要。"""
    if not findings:
        return "无质量异常"
    counts = {}
    for finding in findings:
        counts[finding["check"]] = counts.get(finding["check"], 0) + 1
    parts = ["%s×%d" % (k, v) for k, v in sorted(counts.items())]
    return "%d 项异常（%s）" % (len(findings), "、".join(parts))
