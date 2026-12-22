"""One small table for the transaction and result tests of ``infra/db``, and plain statements on it.

Everything goes through the bound store, so the same test runs on whatever database and backend the
run uses. The row writes and the store's own statement methods live here because test files may not
contain them.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from testkit import db as testdb

ITEMS = "fgt_items"
_WAIT_SECONDS = 60


def _store():
    from flowgate.infra.db import connection

    return connection.get_store()


def create_items() -> None:
    # A deferred foreign key is the one violation that fails the commit itself. MySQL has none: it refuses the row.
    deferral = "" if testdb.db_kind() == "mysql" else " DEFERRABLE INITIALLY DEFERRED"
    execute(f"CREATE TABLE {ITEMS} ("
            "id INTEGER PRIMARY KEY, parent_id INTEGER NULL, name VARCHAR(50) NOT NULL UNIQUE, amount BIGINT NULL, "
            "ratio DOUBLE PRECISION NULL, flag BOOLEAN NULL, seen_at TIMESTAMP NULL, note TEXT NULL, "
            f"FOREIGN KEY (parent_id) REFERENCES {ITEMS} (id) ON DELETE CASCADE{deferral})")


def drop_items() -> None:
    execute(f"DROP TABLE IF EXISTS {ITEMS}")


# statements --------------------------------------------------------------------------------------

def execute(sql: str, params=()) -> None:
    _store()._execute(sql, list(params))


def affected(sql: str, params=()) -> int:
    return _store()._execute_affected(sql, list(params))


def row(sql: str, params=()):
    return _store()._fetch_one(sql, list(params))


def rows(sql: str, params=()) -> list:
    return _store()._fetch_all(sql, list(params))


# rows --------------------------------------------------------------------------------------------

def _insert(item_id: int, name, columns: dict) -> tuple[str, list]:
    values = {"id": item_id, "name": name, **columns}
    marks = ", ".join("?" for _ in values)
    return f"INSERT INTO {ITEMS} ({', '.join(values)}) VALUES ({marks})", list(values.values())


def add(item_id: int, name, **columns) -> None:
    execute(*_insert(item_id, name, columns))


def add_isolated(item_id: int, name, savepoint: str = "sp_item") -> bool:
    """The row through ``insert_isolated``, the store's own savepoint."""
    sql, params = _insert(item_id, name, {})
    return _store().insert_isolated(sql, params, savepoint)


def add_counted(*items: tuple[int, str]) -> int:
    """All ``(id, name)`` rows in one statement; returns the affected row count."""
    marks = ", ".join("(?, ?)" for _ in items)
    return affected(f"INSERT INTO {ITEMS} (id, name) VALUES {marks}", [value for item in items for value in item])


def names() -> list[str]:
    return [found["name"] for found in rows(f"SELECT name FROM {ITEMS} ORDER BY id")]


@contextmanager
def plain_savepoint(name: str = "sp_plain"):
    """A savepoint sent as a plain statement, as the callers that do not use ``insert_isolated`` send it."""
    execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        execute(f"ROLLBACK TO SAVEPOINT {name}")
        execute(f"RELEASE SAVEPOINT {name}")
        raise
    execute(f"RELEASE SAVEPOINT {name}")


# other connections -------------------------------------------------------------------------------

def elsewhere(call):
    """``call()`` on another thread: outside this thread's transaction and on another connection."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(call).result(timeout=_WAIT_SECONDS)


def let_readers_and_a_writer_overlap() -> None:
    """SQLite in WAL mode, as the server sets it at boot; otherwise an open read blocks the other writer's commit."""
    if testdb.db_kind() == "sqlite":
        assert row("PRAGMA journal_mode = WAL")["journal_mode"] == "wal"
