"""Stand-ins below ``FlowGateStore``: backends that record, refuse or are overtaken."""
from __future__ import annotations

import importlib
import re
import sqlite3
from collections import Counter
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


def before_statement(store, statement: str, act) -> None:
    """Run ``act()`` once, in the same transaction, just before the first statement that starts with ``statement``."""
    waiting = [act]

    def before(sql):
        if waiting and sql.lstrip().startswith(statement):
            waiting.pop()()

    store._db = _WatchedBackend(store._db, before)


def refuse_in_driver(store, statement: str, *args, times: "int | None" = None) -> list[str]:
    """The driver answers a statement that starts with ``statement`` with its ``OperationalError(*args)``.

    With ``times`` only the first ones are refused. Returns the list that receives every refused statement.
    """
    from testkit import db

    driver = importlib.import_module({"sqlite": "sqlite3", "postgres": "psycopg2", "mysql": "pymysql"}[db.db_kind()])
    refused: list[str] = []

    def refuse(sql):
        if sql.lstrip().startswith(statement) and (times is None or len(refused) < times):
            refused.append(sql)
            raise driver.OperationalError(*args)

    engine = getattr(store._db, "_engine", None)
    if engine is None:
        store._db = _WatchedBackend(store._db, refuse)
        return refused

    def do_execute(_cursor, sql, _parameters, _context):
        refuse(sql)

    # Raised where the driver would raise it, so the engine wraps the error and has to unwrap it again.
    db.listen_until_test_end(engine, "do_execute", do_execute)
    return refused


# ── MySQL's rules on the run's database ──────────────────────────────────────

_UPDATED_TABLE = re.compile(r'\s*UPDATE\s+(\w+|"\w+")', re.IGNORECASE)     # a reserved name is quoted: "groups"


class _MysqlRulesTransaction:
    """Runs MySQL text on another database; an UPDATE counts only the rows whose values it changed."""

    def __init__(self, txn, sent: list, kind: str):
        self._txn, self._sent, self._kind = txn, sent, kind

    def __getattr__(self, name):
        return getattr(self._txn, name)

    def execute(self, sql, params=None):
        self._sent.append(sql)
        text = _from_mysql(sql, self._kind)
        updated = _UPDATED_TABLE.match(text)
        if updated is None:
            return self._txn.execute(text, params)
        before = self._rows(updated.group(1))
        self._txn.execute(text, params)
        return SimpleNamespace(rowcount=sum((before - self._rows(updated.group(1))).values()))

    def _rows(self, table: str) -> Counter:
        self._txn.execute(f"SELECT * FROM {table}")
        return Counter(repr(sorted(row.items())) for row in self._txn.fetchall())


def _from_mysql(sql: str, kind: str) -> str:
    if sql.startswith("SHOW VARIABLES LIKE 'innodb_snapshot_isolation'"):
        return """SELECT 'innodb_snapshot_isolation' AS "Variable_name", 'ON' AS "Value" """
    if sql.startswith("SET SESSION innodb_snapshot_isolation"):
        return "SELECT 1"
    text = sql.replace("`", '"')
    if kind == "sqlite":
        text = text.removesuffix(" FOR UPDATE").replace("%s", "?").replace("%%", "%")
        text = text.replace("information_schema.tables WHERE table_name=",
                            "sqlite_master WHERE type='table' AND name=")
    return text


class _MysqlRulesBackend:
    def __init__(self, backend, sent: list, kind: str):
        from flowgate.infra.db import dialect

        self.db_type = dialect.MYSQL
        self._backend, self._sent, self._kind = backend, sent, kind

    def __getattr__(self, name):
        return getattr(self._backend, name)

    @contextmanager
    def begin_transaction(self):
        with self._backend.begin_transaction() as txn:
            if self._kind == "sqlite":
                # What the store sends itself when it knows that it is on SQLite.
                txn.execute("PRAGMA foreign_keys = ON")
                txn.execute("BEGIN")
            yield _MysqlRulesTransaction(txn, self._sent, self._kind)

    def execute(self, sql, params=None):
        return self._backend.execute(_from_mysql(sql, self._kind), params)

    def fetch_one(self, sql, params=None):
        return self._backend.fetch_one(_from_mysql(sql, self._kind), params)

    def fetch_all(self, sql, params=None):
        return self._backend.fetch_all(_from_mysql(sql, self._kind), params)


@contextmanager
def mysql_rules(store):
    """Inside the block ``store`` takes its MySQL paths, whatever database the run uses.

    It sends MySQL text, and an UPDATE that leaves every row as it was counts 0. Statements only MySQL
    understands (``ON DUPLICATE KEY UPDATE``) do not run. Yields the list of the statements its transactions
    send. On a MySQL run the database itself follows the rules and only the list is added.
    """
    from testkit import db

    sent: list[str] = []
    kind, backend = db.db_kind(), store._db
    store._db = (_WatchedBackend(backend, sent.append) if kind == "mysql"
                 else _MysqlRulesBackend(backend, sent, kind))
    try:
        yield sent
    finally:
        store._db = backend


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
