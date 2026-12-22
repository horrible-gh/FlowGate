"""SQLAlchemy engine behind ``FlowGateStore``: the database and transaction objects it runs SQL on.

SQLAlchemy manages connections and passes finished SQL to the driver. What callers rely on stays
the driver's own: result values, row counts, error classes and the moment a transaction begins.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from contextlib import contextmanager, nullcontext, suppress
from typing import Any, Callable, Iterator

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DisconnectionError, InvalidRequestError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolWaitTimeout
from sqlalchemy.pool import NullPool, QueuePool

from flowgate.infra.db.dialect import MYSQL, POSTGRESQL, SQLITE
from flowgate.infra.db.resilience import ConnectionsNotClosed

log = logging.getLogger(__name__)

_KINDS = {"sqlite": SQLITE, "sqlite3": SQLITE, "local": SQLITE, "mysql": MYSQL, "postgres": POSTGRESQL}
_SQLITE_PARALLEL_QUERIES = 5
_SQLITE_LOCK_WAIT_SECONDS = 5.0
_SAVEPOINT = re.compile(r"\s*SAVEPOINT\b", re.IGNORECASE)


class PoolTimeoutError(RuntimeError):
    """No query slot or pooled connection became free in time; ``resilience`` answers 503 by this name."""


class SizedPool(QueuePool):
    """A pool that reports the sizes it was really built with."""

    @property
    def minconn(self) -> int:
        return self.size()

    @property
    def maxconn(self) -> int:
        return self.size() + self._max_overflow


class UnpooledConnections(NullPool):
    """Keeps no idle connection and has no upper bound of its own."""

    minconn = 0
    maxconn = None


# ── errors ───────────────────────────────────────────────────────────────────

def _driver_error(error: SQLAlchemyError, dbapi: Any) -> BaseException:
    original = getattr(error, "orig", None)
    if isinstance(original, BaseException):
        return original
    if isinstance(error, PoolWaitTimeout):
        return PoolTimeoutError(str(error.args[0]))
    if isinstance(error, (DisconnectionError, InvalidRequestError)):
        return dbapi.InterfaceError(str(error.args[0]) if error.args else "connection is not usable")
    return error


def _call(dbapi: Any, operation: Callable, *args) -> Any:
    try:
        return operation(*args)
    except SQLAlchemyError as error:
        original = _driver_error(error, dbapi)
    # Raised outside the handler: a SQLAlchemy OperationalError left in the cause chain would turn
    # every restored error (a deadlock, for one) into a 503 and carry its SQL into the logs.
    try:
        raise original
    finally:
        del original


# ── rows ─────────────────────────────────────────────────────────────────────

def _columns(cursor: Any, db_type: int) -> list[tuple[str, int]]:
    """``(key, position)`` per result column; each database keeps its driver's rule for equal names."""
    if db_type == MYSQL:
        keys: list[str] = []
        for field in cursor._result.fields:
            keys.append(f"{field.table_name}.{field.name}" if field.name in keys else field.name)
        return [(key, position) for position, key in enumerate(keys)]
    names = [column[0] for column in cursor.description]
    if db_type == SQLITE:
        # sqlite3.Row finds a value by name: the first match, ignoring ASCII case.
        folded = [name.lower() if name.isascii() else name for name in names]
        return [(name, folded.index(fold)) for name, fold in zip(names, folded)]
    return [(name, position) for position, name in enumerate(names)]


def _positional(params: Any) -> tuple:
    if params is None:
        return ()
    if isinstance(params, (list, tuple)):
        return tuple(params)
    raise TypeError(f"SQL parameters must be a list or a tuple, not {type(params).__name__}")


# ── transaction ──────────────────────────────────────────────────────────────

class StatementOutcome:
    """What is left of an executed statement: the driver's row count."""

    __slots__ = ("rowcount",)

    def __init__(self, rowcount: int):
        self.rowcount = rowcount


class SQLAlchemyTransaction:
    """One connection with its transaction and the result of its latest statement.

    ``FlowGateStore`` tests this object for truth, so it defines neither ``__len__`` nor ``__bool__``.
    """

    def __init__(self, engine: Engine, db_type: int):
        self._db_type = db_type
        self._dbapi = engine.dialect.loaded_dbapi
        self._connection = _call(self._dbapi, engine.connect)
        # Nothing is sent here. The driver opens its transaction with the first statement that needs one.
        self._transaction = self._connection.begin()
        self._result: Any = None
        self._keys: "list[tuple[str, int]] | None" = None
        self._row_read = False
        self.cursor: "StatementOutcome | None" = None

    @property
    def conn(self) -> Any:
        """The driver's own connection."""
        return _call(self._dbapi, lambda: self._connection.connection.driver_connection)

    def execute(self, sql: str, params: Any = None) -> StatementOutcome:
        values = _positional(params)
        self._close_result()
        if self._db_type == SQLITE and _SAVEPOINT.match(sql) and not self.conn.in_transaction:
            # A savepoint that opens the transaction itself would commit on RELEASE.
            self._send("BEGIN", ())
        result = self._send(sql, values)
        self._result = result
        self._keys = _columns(result.cursor, self._db_type) if result.returns_rows else None
        self.cursor = StatementOutcome(result.rowcount)
        return self.cursor

    def fetchone(self) -> "dict | None":
        if not self._has_rows():
            return None
        row = _call(self._dbapi, self._result.fetchone)
        if row is None:
            return None
        self._row_read = True
        return self._as_dict(row)

    def fetchall(self) -> "list[dict] | tuple[()]":
        if not self._has_rows():
            return []
        rows = [self._as_dict(row) for row in _call(self._dbapi, self._result.fetchall)]
        if rows:
            self._row_read = True
        elif self._db_type == MYSQL and not self._row_read:
            # pymysql hands out a result set without rows as its own empty tuple; every other result is a list.
            return ()
        return rows

    def _send(self, sql: str, values: tuple) -> Any:
        return _call(self._dbapi, self._connection.exec_driver_sql, sql, values)

    def _as_dict(self, row: Any) -> dict:
        return {key: row[position] for key, position in self._keys}

    def _has_rows(self) -> bool:
        if self._keys is None and self._db_type == POSTGRESQL:
            raise self._dbapi.ProgrammingError("no results to fetch")
        return self._keys is not None

    def _close_result(self) -> None:
        result, self._result, self._keys, self.cursor = self._result, None, None, None
        self._row_read = False
        if result is not None:
            result.close()

    def _commit(self) -> None:
        self._close_result()
        _call(self._dbapi, self._transaction.commit)

    def _abandon(self) -> None:
        """Roll back and return the connection; a failure here is logged and hides no earlier error."""
        try:
            if self._transaction.is_active:
                self._transaction.rollback()
            elif not self._connection.invalidated:
                # After a failed commit SQLAlchemy considers the transaction over, the driver does not.
                self.conn.rollback()
        except Exception as error:
            _log_cleanup("rollback", error)
            with suppress(Exception):
                self._connection.invalidate()
        self._release()

    def _release(self) -> None:
        try:
            self._close_result()
            self._connection.close()
        except Exception as error:
            _log_cleanup("connection return", error)


def _log_cleanup(step: str, error: Exception) -> None:
    log.warning("database %s failed type=%s", step, type(getattr(error, "orig", None) or error).__name__)


# ── database ─────────────────────────────────────────────────────────────────

class SQLAlchemyDatabase:
    """The object ``FlowGateStore`` holds as its database.

    ``execute`` commits by itself, so there is no ``commit``. PostgreSQL transactions take one of the
    query slots; the other databases count only the statements outside a transaction.
    """

    def __init__(self, engine: Engine, db_type: int, *, max_parallel_queries: int,
                 acquire_timeout: "float | None" = None, log_statements: bool = False):
        self.db_type = db_type
        self.max_parallel_queries = max_parallel_queries
        self._engine = engine
        self._acquire_timeout = acquire_timeout
        self._log_statements = log_statements
        self._slots = threading.Semaphore(max_parallel_queries)

    @property
    def pool(self) -> Any:
        """The pool the startup check reads its sizes from; only PostgreSQL has one."""
        return self._engine.pool if self.db_type == POSTGRESQL else None

    @contextmanager
    def begin_transaction(self) -> Iterator[SQLAlchemyTransaction]:
        with self._slot() if self.db_type == POSTGRESQL else nullcontext():
            transaction = SQLAlchemyTransaction(self._engine, self.db_type)
            try:
                yield transaction
                transaction._commit()
            except BaseException:
                transaction._abandon()
                raise
            transaction._release()

    def execute(self, sql: str, params: Any = None) -> None:
        def run(transaction: SQLAlchemyTransaction) -> None:
            transaction.execute(sql, params)
            if transaction._keys is not None:
                transaction.fetchall()   # rows of RETURNING are read before the commit
            transaction._commit()

        self._outside_transaction(sql, params, run)

    def fetch_one(self, sql: str, params: Any = None) -> "dict | None":
        def run(transaction: SQLAlchemyTransaction) -> "dict | None":
            transaction.execute(sql, params)
            return transaction.fetchone()

        return self._outside_transaction(sql, params, run)

    def fetch_all(self, sql: str, params: Any = None) -> "list[dict] | tuple[()]":
        def run(transaction: SQLAlchemyTransaction) -> "list[dict] | tuple[()]":
            transaction.execute(sql, params)
            return transaction.fetchall()

        return self._outside_transaction(sql, params, run)

    def close(self) -> None:
        self._engine.dispose()

    def _outside_transaction(self, sql: str, params: Any, run: Callable) -> Any:
        with self._slot():
            if self._log_statements:
                print(sql)
                print(params)
            transaction = SQLAlchemyTransaction(self._engine, self.db_type)
            try:
                value = run(transaction)
            except BaseException as error:
                log.warning("database statement failed type=%s sql=%s", type(error).__name__, sql)
                transaction._abandon()
                raise
            transaction._release()
            return value

    @contextmanager
    def _slot(self) -> Iterator[None]:
        if not self._slots.acquire(timeout=self._acquire_timeout):
            raise PoolTimeoutError(f"Timed out after {self._acquire_timeout}s waiting for a free query slot "
                                   f"(max_parallel_queries={self.max_parallel_queries}).")
        try:
            yield
        finally:
            self._slots.release()


# ── start ────────────────────────────────────────────────────────────────────

def open_database(db_type: str, **settings: Any) -> SQLAlchemyDatabase:
    """The database object of ``create_database`` once it answered a query; else stop the start."""
    return _answering(_prepared(lambda: create_database(db_type, **settings)))


def switch_database(previous: Any, close_previous: "Callable[[Any], None]",
                    prepare: "Callable[[], SQLAlchemyDatabase]") -> SQLAlchemyDatabase:
    """Close ``previous`` and return the prepared database once it answers a query; else stop the start.

    ``prepare`` builds the object without connecting and ``close_previous`` raises unless every old
    connection is seen closed, so two pools are never open together.
    """
    database = _prepared(prepare)
    try:
        close_previous(previous)
    except ConnectionsNotClosed as error:
        raise _start_stopped(f"the previous connections are not closed: {error}") from None
    except Exception as error:
        raise _start_stopped(f"the previous connections are not closed ({type(error).__name__})") from None
    return _answering(database)


def _prepared(prepare: "Callable[[], SQLAlchemyDatabase]") -> SQLAlchemyDatabase:
    try:
        return prepare()
    except Exception as error:
        raise _start_stopped(f"the engine could not be prepared ({type(error).__name__})") from None


def _answering(database: SQLAlchemyDatabase) -> SQLAlchemyDatabase:
    try:
        database.fetch_one("SELECT 1 AS answer")
    except Exception as error:
        with suppress(Exception):
            database.close()
        # A driver message can name the host and the user.
        raise _start_stopped(f"the database did not answer ({type(error).__name__})") from None
    return database


def _start_stopped(reason: str) -> SystemExit:
    return SystemExit(f"The database engine could not start: {reason}.")


# ── engine ───────────────────────────────────────────────────────────────────

def create_database(db_type: str, *, path: str = "", host: str = "", port: "int | None" = None, user: str = "",
                    password: str = "", database: str = "", log_statements: bool = False,
                    max_parallel_queries: int = 5, acquire_timeout: float = 30.0, pool_min: int = 1, pool_max: int = 5,
                    max_lifetime: "float | None" = None, max_idle: "float | None" = None) -> SQLAlchemyDatabase:
    """Build the database object for a ``DB_TYPE`` value. No connection is opened."""
    kind = _KINDS.get(db_type)
    if kind is None:
        raise ValueError(f"DB_TYPE='{db_type}' is not one of {', '.join(_KINDS)}")
    if kind == SQLITE:
        engine = _engine(URL.create("sqlite+pysqlite", database=path), poolclass=UnpooledConnections,
                         connect_args={"check_same_thread": False, "timeout": _SQLITE_LOCK_WAIT_SECONDS})
        return SQLAlchemyDatabase(engine, kind, max_parallel_queries=_SQLITE_PARALLEL_QUERIES)

    address = {"host": host or None, "username": user or None, "password": password or None,
               "database": database or None}
    if kind == MYSQL:
        # client_flag replaces the FOUND_ROWS flag SQLAlchemy sets: UPDATE counts the rows it changed.
        engine = _engine(URL.create("mysql+pymysql", port=port or 3306, **address), poolclass=UnpooledConnections,
                         pool_reset_on_return=None, connect_args={"client_flag": 0})
    else:
        engine = _engine(URL.create("postgresql+psycopg2", port=port or 5432, **address), use_native_hstore=False,
                         **_postgres_pool(pool_min, pool_max, acquire_timeout, max_lifetime))
        if pool_min > 0:
            check_reused_connections(engine, max_idle)
    return SQLAlchemyDatabase(engine, kind, max_parallel_queries=max_parallel_queries, acquire_timeout=acquire_timeout,
                              log_statements=log_statements)


def _engine(url: URL, **options: Any) -> Engine:
    return create_engine(url, hide_parameters=True, execution_options={"preserve_rowcount": True}, **options)


def _postgres_pool(pool_min: int, pool_max: int, acquire_timeout: float, max_lifetime: "float | None") -> dict:
    if pool_min <= 0:
        return {"poolclass": UnpooledConnections}   # pool_size=0 would mean "no limit"
    return {"poolclass": SizedPool, "pool_size": pool_min, "max_overflow": max(pool_max - pool_min, 0),
            "pool_timeout": acquire_timeout, "pool_recycle": -1 if max_lifetime is None else max_lifetime,
            "pool_use_lifo": True}


def check_reused_connections(engine: Engine, max_idle: "float | None") -> None:
    """Replace a pooled connection that was idle too long or no longer answers, one connection at a time.

    ``pool_pre_ping`` asks the server before the idle time is looked at, so it can hang on a
    connection a proxy dropped long ago.
    """
    dialect = engine.dialect

    @event.listens_for(engine, "checkin")
    def remember_return(_dbapi_connection, record):
        record.info["returned"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def refuse_unusable(dbapi_connection, record, _proxy):
        returned = record.info.pop("returned", None)
        if returned is None:
            return
        if max_idle is not None and time.monotonic() - returned > max_idle:
            raise DisconnectionError("connection exceeded its idle limit")
        try:
            dialect.do_ping(dbapi_connection)
        except dialect.loaded_dbapi.Error as error:
            log.warning("database checkout failed type=%s", type(error).__name__)
            raise DisconnectionError("connection did not answer") from error
