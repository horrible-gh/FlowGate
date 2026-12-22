"""SQL translation samples for the ``infra/db`` dialect tests.

Each case is ``(name, sqlite_sql, mysql_sql, postgres_sql)``: the SQLite-dialect statement the
product writes and what ``flowgate.infra.db.dialect.translate`` must hand to the MySQL and the
PostgreSQL driver. The samples live here because test files may not contain SQL row writes.
"""
from __future__ import annotations

_NOW_MY = "DATE_FORMAT(UTC_TIMESTAMP(3), '%%Y-%%m-%%dT%%H:%%i:%%S.%%fZ')"
_NOW_PG = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')"

TRANSLATION_CASES = [
    ("placeholders_outside_literals",
     "SELECT * FROM t WHERE a = ? AND b = 'x?y'",
     "SELECT * FROM t WHERE a = %s AND b = 'x?y'",
     "SELECT * FROM t WHERE a = %s AND b = 'x?y'"),
    ("percent_is_doubled",
     "SELECT * FROM t WHERE n LIKE 'a%'",
     "SELECT * FROM t WHERE n LIKE 'a%%'",
     "SELECT * FROM t WHERE n LIKE 'a%%'"),
    ("line_comment_is_left_alone",
     "SELECT ? -- why?\nFROM t",
     "SELECT %s -- why?\nFROM t",
     "SELECT %s -- why?\nFROM t"),
    ("upsert_do_update",
     "INSERT INTO t (a, b) VALUES (?, ?) ON CONFLICT (a) DO UPDATE SET b = excluded.b",
     "INSERT INTO t (a, b) VALUES (%s, %s) ON DUPLICATE KEY UPDATE b = VALUES(b)",
     "INSERT INTO t (a, b) VALUES (%s, %s) ON CONFLICT (a) DO UPDATE SET b = excluded.b"),
    ("upsert_conditional_where_is_dropped_for_mysql",
     "INSERT INTO t (a, b) VALUES (?, ?) ON CONFLICT (a) DO UPDATE SET b = excluded.b WHERE t.b < excluded.b",
     "INSERT INTO t (a, b) VALUES (%s, %s) ON DUPLICATE KEY UPDATE b = VALUES(b)",
     "INSERT INTO t (a, b) VALUES (%s, %s) ON CONFLICT (a) DO UPDATE SET b = excluded.b WHERE t.b < excluded.b"),
    ("upsert_own_column_reference",
     "INSERT INTO t (a, n) VALUES (?, 1) ON CONFLICT (a) DO UPDATE SET n = t.n + 1",
     "INSERT INTO t (a, n) VALUES (%s, 1) ON DUPLICATE KEY UPDATE n = n + 1",
     "INSERT INTO t (a, n) VALUES (%s, 1) ON CONFLICT (a) DO UPDATE SET n = t.n + 1"),
    ("on_conflict_do_nothing",
     "INSERT INTO t (a) VALUES (?) ON CONFLICT DO NOTHING",
     "INSERT IGNORE INTO t (a) VALUES (%s)",
     "INSERT INTO t (a) VALUES (%s) ON CONFLICT DO NOTHING"),
    ("insert_or_ignore",
     "INSERT OR IGNORE INTO t (a) VALUES (?)",
     "INSERT IGNORE INTO t (a) VALUES (%s)",
     "INSERT INTO t (a) VALUES (%s) ON CONFLICT DO NOTHING"),
    ("insert_or_replace",
     "INSERT OR REPLACE INTO t (a) VALUES (?)",
     "REPLACE INTO t (a) VALUES (%s)",
     "INSERT OR REPLACE INTO t (a) VALUES (%s)"),
    ("last_insert_rowid",
     "SELECT last_insert_rowid()",
     "SELECT LAST_INSERT_ID()",
     "SELECT lastval()"),
    ("strftime_now",
     "UPDATE t SET at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
     f"UPDATE t SET at = {_NOW_MY} WHERE id = %s",
     f"UPDATE t SET at = {_NOW_PG} WHERE id = %s"),
    ("datetime_now",
     "UPDATE t SET at = datetime('now') WHERE id = ?",
     "UPDATE t SET at = DATE_FORMAT(UTC_TIMESTAMP(), '%%Y-%%m-%%d %%H:%%i:%%S') WHERE id = %s",
     "UPDATE t SET at = to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS') WHERE id = %s"),
]


# ── rows for the savepoint tests of ``FlowGateStore.insert_isolated`` ───────────
# ``graph_card_completion_meta`` is a plain key/value table with a primary key and a NOT NULL value:
# one statement gives both a unique violation (same key) and a non-unique one (NULL value).

META_INSERT = "INSERT INTO graph_card_completion_meta (meta_key, meta_value) VALUES (?, ?)"


def meta_value(key: str):
    """The stored value of ``key``, or None; reads inside the open transaction when there is one."""
    from flowgate.infra.db import connection

    row = connection.get_store()._fetch_one(
        "SELECT meta_value FROM graph_card_completion_meta WHERE meta_key = ?", [key])
    return None if row is None else row["meta_value"]


# ── rows for the tests of the SQLAlchemy database object ───────────────────────
# The table belongs to the test, in a database file of its own.

ENGINE_TABLE = "CREATE TABLE engine_rows (id INTEGER PRIMARY KEY, label TEXT NOT NULL)"
ENGINE_INSERT = "INSERT INTO engine_rows (id, label) VALUES (?, ?)"
ENGINE_CHILD_TABLE = ("CREATE TABLE engine_children (id INTEGER PRIMARY KEY, "
                      "row_id INTEGER REFERENCES engine_rows (id) DEFERRABLE INITIALLY DEFERRED)")
ENGINE_CHILD_INSERT = "INSERT INTO engine_children (id, row_id) VALUES (?, ?)"
