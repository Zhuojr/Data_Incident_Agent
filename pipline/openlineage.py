import json
import sqlite3

import config

ROW_DROP_RATIO = 0.70

def load_events(path):
    with open(path,encoding='utf-8') as handle:
        text=handle.read().strip()

    if not text:
        return []
    if text.startswith('['):
        return json.loads(text)

    return  [json.loads(line) for line in text.splitlines() if line.strip()]



def to_change_events(events, state=None):
    state = state or {}
    changes = []

    for event in events:
        if (event.get("eventType") or "").upper() != "COMPLETE":
            continue
        event_time = _ts(event.get("eventTime"))
        for output in event.get("outputs") or []:
            name = output.get("name")
            if not name:
                continue
            facets = output.get("facets") or {}
            schema = facets.get("schema") or {}
            fields = [f.get("name") for f in (schema.get("fields") or [])
                      if f.get("name")]
            stats = facets.get("outputStatistics") or {}
            row_count = stats.get("rowCount")

            previous = state.get(name)

            if previous is None:
                state[name] = {"columns": list(fields),
                               "row_count": row_count}
                continue

            if fields:
                dropped = [c for c in previous["columns"] if c not in fields]
                added = [c for c in fields if c not in previous["columns"]]
                for column in dropped:
                    changes.append(_change(event_time, name, "drop_column",
                                           column, "输出 schema 少了字段"))
                for column in added:
                    changes.append(_change(event_time, name, "add_column",
                                           column, "输出 schema 多了字段"))
                state[name]["columns"] = list(fields)

            if row_count is not None and previous.get("row_count"):
                before = previous["row_count"]
                if before and row_count < before * ROW_DROP_RATIO:
                    changes.append(
                        _change(event_time, name, "row_drop", None, "行数 %s → %s（下降 %.0f%%）" %
                        ( before, row_count,(1 - float(row_count) / before) * 100)))
            if row_count is not None:
                state[name]["row_count"] = row_count

    return changes, state


def store_events(db_path, changes):

    if not changes:
        return 0
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS raw_change_events ("
            " event_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " event_time TEXT NOT NULL,"
            " table_name TEXT NOT NULL,"
            " change_type TEXT NOT NULL,"
            " column_name TEXT,"
            " detail TEXT)")
        conn.executemany(
            "INSERT INTO raw_change_events "
            "(event_time, table_name, change_type, column_name, detail) "
            "VALUES (?,?,?,?,?)",
            [(c["event_time"], c["table_name"], c["change_type"],
              c["column_name"], c["detail"]) for c in changes])
        conn.commit()
        return len(changes)
    finally:
        conn.close()


def load_state(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (IOError, OSError, ValueError):
        return {}


def save_state(path, state):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=1)


def _change(event_time, table, change_type, column, detail):
    return {"event_time": event_time or config_now(), "table_name": table,
            "change_type": change_type, "column_name": column,
            "detail": detail}


def _ts(value):
    """OpenLineage 用 ISO8601（带 T 和 Z），我们的表用 'YYYY-MM-DD HH:MM:SS'。"""
    if not value:
        return config_now()
    return (value.replace("T", " ").replace("Z", "")
            .split(".")[0])


def config_now():
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S")
