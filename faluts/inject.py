import sqlite3
import time

DEFAULTS = {
    "drop_column": {"table": "raw_products", "column": "cost_price"},
    "null_spike": {"table": "raw_orders", "column": "customer_id"},
    "row_drop": {"table": "raw_order_items", "column": None},
    "truncate": {"table": "raw_orders", "column": None},
    "value_drift": {"table": "raw_orders", "column": "status"},
    "duplicate_rows": {"table": "raw_order_items", "column": None},
}

DESCRIPTIONS = {
    "drop_column": "上游删除了字段",
    "null_spike": "上游 join key 出现大量空值",
    "row_drop": "上游同步只到达了 10% 的数据",
    "truncate": "上游表被清空",
    "value_drift": "枚举值大小写漂移（paid → PAID）",
    "duplicate_rows": "上游重复推送，行数翻倍",
}

def list_faults():
    return sorted(DEFAULTS)

def apply(conn, kind, table=None, column=None, ratio=None):
    """
    注入一种故障，并写一条变更事件。返回事件字典。
    调用方负责在干净运行、保存基线之后再调用它。
    """
    if kind not in DEFAULTS:
        raise ValueError("未知故障类型：%s（可选：%s）"
                         % (kind, ", ".join(list_faults())))

    table = table or DEFAULTS[kind]["table"]
    column = column or DEFAULTS[kind]["column"]
    detail = DESCRIPTIONS[kind]

    if kind == "drop_column":
        _drop_column(conn, table, column)
    elif kind == "null_spike":
        _null_spike(conn, table, column, ratio or 0.40)
    elif kind == "row_drop":
        _row_drop(conn, table, ratio or 0.90)
    elif kind == "truncate":
        conn.execute("DELETE FROM %s" % table)
    elif kind == "value_drift":
        conn.execute("UPDATE %s SET %s = upper(%s)"
                     % (table, column, column))
    elif kind == "duplicate_rows":
        _duplicate(conn, table)
    conn.commit()

    event = {
        "event_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "table_name": table,
        "change_type": kind,
        "column_name": column,
        "detail": detail,
    }
    conn.execute(
        "INSERT INTO raw_change_events "
        "(event_time, table_name, change_type, column_name, detail) "
        "VALUES (?,?,?,?,?)",
        (event["event_time"], event["table_name"], event["change_type"],
         event["column_name"], event["detail"]))
    conn.commit()
    return event

def _drop_column(conn, table, column):
    columns = [row[1] for row in
               conn.execute("PRAGMA table_info(%s)" % table).fetchall()]
    if column not in columns:
        raise ValueError("%s 没有字段 %s" % (table, column))
    keep = [c for c in columns if c != column]
    conn.execute("ALTER TABLE %s RENAME TO _fault_backup" % table)
    conn.execute("CREATE TABLE %s AS SELECT %s FROM _fault_backup"
                 % (table, ", ".join(keep)))
    conn.execute("DROP TABLE _fault_backup")


def _null_spike(conn, table, column, ratio):
    # 上游把这一列改成了可空并写进 NULL —— 先把 NOT NULL 约束去掉
    info = conn.execute("PRAGMA table_info(%s)" % table).fetchall()
    target = [row for row in info if row[1] == column]
    if target and target[0][3] == 1:                  # notnull flag
        conn.execute("ALTER TABLE %s RENAME TO _null_backup" % table)
        conn.execute("CREATE TABLE %s AS SELECT * FROM _null_backup" % table)
        conn.execute("DROP TABLE _null_backup")

    keep_every = max(1, int(round(1.0 / ratio)))
    conn.execute(
        "UPDATE %s SET %s = NULL WHERE rowid %% %d = 0"
        % (table, column, keep_every))


def _row_drop(conn, table, ratio):
    keep_every = max(1, int(round(1.0 / (1.0 - ratio))))
    conn.execute("DELETE FROM %s WHERE rowid %% %d != 0" % (table, keep_every))


def _duplicate(conn, table):
    """
    重复推送：整表复制一份。
    有主键的表会冲突，这时给第一列（假定是业务主键）加 -dup 后缀
    """
    try:
        conn.execute("INSERT INTO %s SELECT * FROM %s" % (table, table))
        return
    except sqlite3.IntegrityError:
        conn.rollback()

    columns = [row[1] for row in
               conn.execute("PRAGMA table_info(%s)" % table).fetchall()]
    key, rest = columns[0], columns[1:]
    projection = "%s || '-dup'" % key
    if rest:
        projection += ", " + ", ".join(rest)
    conn.execute("INSERT INTO %s SELECT %s FROM %s"
                 % (table, projection, table))
