# -*- coding: utf-8 -*-
"""
统一的数仓访问层：按文件魔数分派 SQLite / DuckDB
===============================================================================
为什么需要它？
    主项目原本只有 SQLite（标准库 sqlite3）。接 dbt 之后库是 DuckDB：
      · sqlite3.connect() 打不开它（file is not a database）
      · 而且 dbt 的 staging 是 VIEW，定义里引用了 attach 进来的 src.main.raw_*
        独立打开 duckdb 时如果没有 src，查 view 会报
        "schema src.main does not exist"

设计原则：
    1. 不按后缀判断，按文件头魔数
         SQLite: 第 0 字节起 "SQLite format 3\\x00"
         DuckDB: 第 8 字节起 "DUCK"
    2. duckdb 延迟导入：没装时给可执行的提示
    3. attaches: [(alias, path)] —— 把 SQLite 源库挂进来，view 才能解析
===============================================================================
"""
import os
import sqlite3

SQLITE_MAGIC = b"SQLite format 3\x00"
DUCKDB_MAGIC_OFFSET = 8
DUCKDB_MAGIC = b"DUCK"


def detect(path):
    """返回 'sqlite' 或 'duckdb'。文件不存在时按后缀兜底。"""
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except (IOError, OSError):
        return "duckdb" if str(path).lower().endswith(".duckdb") else "sqlite"

    if head.startswith(SQLITE_MAGIC):
        return "sqlite"
    if head[DUCKDB_MAGIC_OFFSET:DUCKDB_MAGIC_OFFSET + 4] == DUCKDB_MAGIC:
        return "duckdb"
    return "duckdb" if str(path).lower().endswith(".duckdb") else "sqlite"


def connect(path, read_only=False, attaches=None):
    """
    返回 (kind, connection)。

    attaches: [(alias, sqlite_path), ...]
        仅对 DuckDB 生效；把源库挂进来，dbt 的 view 才能被查询。
    """
    kind = detect(path)
    if kind == "sqlite":
        return kind, sqlite3.connect(path, timeout=10)

    attaches = attaches or []
    try:
        import duckdb
    except ImportError:
        raise RuntimeError(
            "这个库是 DuckDB（%s），但当前 Python 没有 duckdb 包。\n"
            "  用装了 duckdb 的解释器运行，例如：\n"
            "    \"D:\\编程\\python\\python版本\\python3.11.4\\python.exe\" "
            "main.py dbt ...\n"
            "  或者：pip install duckdb" % os.path.basename(str(path)))

    if attaches:
        # 有附加库时优先只读；只读下 ATTACH 失败就退回读写（只为解析 view）
        try:
            conn = duckdb.connect(str(path), read_only=True)
            _apply_attaches(conn, attaches)
            return kind, conn
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
        conn = duckdb.connect(str(path))
        _apply_attaches(conn, attaches)
        return kind, conn

    return kind, duckdb.connect(str(path), read_only=read_only)


def _apply_attaches(conn, attaches):
    for alias, source in attaches:
        conn.execute("ATTACH '%s' AS %s (TYPE SQLITE)"
                     % (str(source).replace("'", "''"), str(alias)))


def errors_of(conn):
    """返回当前连接对应的异常基类元组，供上层 except 使用。
    注意：duckdb 连接的模块名是 C 扩展 `_duckdb`，不能只匹配 "duckdb"。"""
    module = type(conn).__module__.split(".")[0]
    if "duckdb" in module:
        import duckdb
        return (duckdb.Error,)
    return (sqlite3.Error,)


def quote(name):
    return '"%s"' % str(name).replace('"', '""')


def relation_sql(relation):
    """
    dbt 的 relation_name 自带引号（"db"."schema"."tbl"），直接可用；
    裸表名（stg_orders）按 . 分段加引号。
    """
    relation = str(relation or "").strip()
    if not relation:
        raise ValueError("relation 为空")
    if '"' in relation:
        return relation
    return ".".join(quote(part) for part in relation.split("."))


def columns(conn, relation):
    """用 SELECT * LIMIT 0 的 description 取列名，SQLite / DuckDB 通用。"""
    cursor = conn.execute("SELECT * FROM %s LIMIT 0" % relation_sql(relation))
    return [item[0] for item in (cursor.description or [])]


def count_rows(conn, relation):
    return conn.execute(
        "SELECT COUNT(*) FROM %s" % relation_sql(relation)).fetchone()[0]
