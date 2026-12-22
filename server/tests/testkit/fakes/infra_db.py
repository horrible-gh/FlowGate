"""Stand-ins below ``FlowGateStore``: backends that record, refuse or are overtaken, and closes that go wrong."""
from __future__ import annotations

import importlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

_WAIT_SECONDS = 60


def _shape(sql: str) -> str:
    """The statement without its values: ``PRAGMA foreign_keys``, ``ROLLBACK TO``, else the first word."""
    words = sql.replace("=", " ").split()
    first = words[0].upper()
    if first == "PRAGMA":
        return f"PRAGMA {words[1]}"
    if first == "ROLLBACK" and len(words) > 1 and words[1].upper() == "TO":
        return "ROLLBACK TO"
    return first


class _RecordedTransaction:
    """A server database transaction handle; its driver has no trace, so the statements of the store are recorded."""

    def __init__(self, txn, sent: list):
        self._txn, self._sent = txn, sent

    def __getattr__(self, name):
        return getattr(self._txn, name)

    def execute(self, sql, params=None):
        self._sent.append(_shape(sql))
        return self._txn.execute(sql, params)


class _RecordingBackend:
    def __init__(self, backend, sent: list):
        self._backend, self._sent = backend, sent

    def __getattr__(self, name):
        return getattr(self._backend, name)

    @contextmanager
    def begin_transaction(self):
        with self._backend.begin_transaction() as txn:
            conn = getattr(txn, "conn", None)
            if isinstance(conn, sqlite3.Connection):
                conn.set_trace_callback(lambda sql: self._sent.append(_shape(sql)))
                yield txn
            else:
                yield _RecordedTransaction(txn, self._sent)


def record_transactions(store) -> list[str]:
    """The list every later transaction of ``store`` appends its statements to, in the order they are sent.

    On SQLite the connection itself is traced, so the driver's own BEGIN / COMMIT / ROLLBACK are in the list;
    on PostgreSQL and MySQL it holds the statements the store sent.
    """
    sent: list[str] = []
    store._db = _RecordingBackend(store._db, sent)
    return sent


class _RowCountBackend:
    """Answers every statement of a transaction with one result and one cursor row count."""

    def __init__(self, result, cursor_rowcount):
        from flowgate.infra.db import dialect

        self.db_type = dialect.POSTGRESQL
        self._txn = SimpleNamespace(execute=lambda sql, params=None: result,
                                    cursor=SimpleNamespace(rowcount=cursor_rowcount))

    @contextmanager
    def begin_transaction(self):
        yield self._txn


def affected_with(result=None, cursor_rowcount=None) -> int:
    """What the store reports for one write whose driver answers ``result`` and leaves ``cursor_rowcount``."""
    from flowgate.infra.db import connection

    store = connection.FlowGateStore()
    store._db = _RowCountBackend(result, cursor_rowcount)
    return store._execute_affected("UPDATE t SET a = 1")


# ── errors a caller recognizes ───────────────────────────────────────────────

class _WatchedTransaction:
    def __init__(self, txn, before):
        self._txn, self._before = txn, before

    def __getattr__(self, name):
        return getattr(self._txn, name)

    def execute(self, sql, params=None):
        self._before(sql)
        return self._txn.execute(sql, params)


class _WatchedBackend:
    """Calls ``before(sql)`` ahead of every statement of a transaction."""

    def __init__(self, backend, before):
        self._backend, self._before = backend, before

    def __getattr__(self, name):
        return getattr(self._backend, name)

    @contextmanager
    def begin_transaction(self):
        with self._backend.begin_transaction() as txn:
            yield _WatchedTransaction(txn, self._before)


def overtake(store, table: str, rival) -> list:
    """Run ``rival()`` on another connection just before the first row is inserted into ``table``.

    The transaction has already looked and found nothing, so its own write meets the rival's committed row.
    Returns the list that receives what ``rival`` returned.
    """
    outcome: list = []
    waiting = [rival]

    def before(sql):
        if waiting and sql.lstrip().startswith(f"INSERT INTO {table} "):
            call = waiting.pop()
            with ThreadPoolExecutor(max_workers=1) as pool:
                outcome.append(pool.submit(call).result(timeout=_WAIT_SECONDS))

    store._db = _WatchedBackend(store._db, before)
    return outcome


def refuse_in_driver(store, statement: str, *args) -> None:
    """The driver answers a statement that starts with ``statement`` with its ``OperationalError(*args)``."""
    from testkit import db

    driver = importlib.import_module({"sqlite": "sqlite3", "postgres": "psycopg2", "mysql": "pymysql"}[db.db_kind()])

    def refuse(sql):
        if sql.lstrip().startswith(statement):
            raise driver.OperationalError(*args)

    engine = getattr(store._db, "_engine", None)
    if engine is None:
        store._db = _WatchedBackend(store._db, refuse)
        return
    from sqlalchemy import event

    # Raised where the driver would raise it, so the engine wraps the error and has to unwrap it again.
    event.listen(engine, "do_execute", lambda _cursor, sql, _parameters, _context: refuse(sql))


@contextmanager
def no_free_slot(store):
    """Every query slot of the SQLAlchemy backend of ``store`` is taken, and a query waits only a moment for one."""
    database = store._db
    waited, database._acquire_timeout = database._acquire_timeout, 0.05
    for _ in range(database.max_parallel_queries):
        database._slots.acquire()
    try:
        yield
    finally:
        for _ in range(database.max_parallel_queries):
            database._slots.release()
        database._acquire_timeout = waited


# ── closing the previous database object ─────────────────────────────────────

class _Shown(SimpleNamespace):
    """State as a driver object shows it. Reading what is gone raises ``refusal``, or ``AttributeError`` without one."""

    refusal: "Exception | None" = None

    def __getattr__(self, name):
        raise self.refusal or AttributeError(name)

    def hide(self, attribute: str, how: str) -> None:
        delattr(self, attribute)
        if how == "refusing":
            self.refusal = OSError("server.example refused")


class _HeldConnection(_Shown):
    """A connection as psycopg2 (``closed``) or pymysql (``open``) shows it; ``after`` is what its close leaves."""

    def __init__(self, attribute: str, is_open, is_closed, after: str):
        super().__init__(_attribute=attribute, _is_closed=is_closed, _after=after, **{attribute: is_open})

    def close(self):
        if self._after == "closed":
            setattr(self, self._attribute, self._is_closed)
        elif self._after in ("unreadable", "refusing"):
            self.hide(self._attribute, self._after)


class OldDatabase:
    """A sqloader database object holding ``connections``, each named by the state its close leaves it in:
    ``closed``, ``open``, ``unreadable`` (the state is missing) or ``refusing`` (reading it raises the driver's
    error). ``pool`` names the same for the PostgreSQL pool, or ``unlisted`` for one that does not show its
    connections. ``error`` is raised by ``close``.
    """

    def __init__(self, kind: str, connections=(), *, pool: str = "closed", error: "Exception | None" = None,
                 events: "list | None" = None):
        from flowgate.infra.db import dialect

        self.db_type = {"postgres": dialect.POSTGRESQL, "mysql": dialect.MYSQL, "sqlite": dialect.SQLITE}[kind]
        self.events = [] if events is None else events
        self._after, self._error = pool, error
        shown = ("open", True, False) if kind == "mysql" else ("closed", 0, 1)
        self._held = [_HeldConnection(*shown, after) for after in connections]
        if kind == "mysql":
            self.conn = self._held[0]
        elif kind == "postgres":
            # One idle connection, the others borrowed.
            self.pool = _Shown(_pool=self._held[:1], _used=dict(enumerate(self._held[1:])), closed=False)
            if pool == "unlisted":
                del self.pool._pool

    def close(self):
        self.events.append("old closed")
        if self._error is not None:
            raise self._error
        for connection in self._held:
            connection.close()
        if self._after in ("unreadable", "refusing"):
            self.pool.hide("closed", self._after)
        elif hasattr(self, "pool"):
            self.pool.closed = self._after == "closed"


class NewDatabase:
    """The database object that takes over: a query is what makes it connect; ``error`` refuses the connection."""

    def __init__(self, *, error: "Exception | None" = None, events: "list | None" = None):
        self.events = [] if events is None else events
        self._error = error

    def fetch_one(self, sql, params=None):
        self.events.append("new connected")
        if self._error is not None:
            raise self._error
        return {"answer": 1}

    def close(self):
        self.events.append("new closed")
