"""One process at a time prepares a database.

The lock covers everything from judging the database to the last step of the caller. Whoever had to
wait judges the database after getting the lock, because the one before may have changed it.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from sqlalchemy.exc import SQLAlchemyError

from db_migration.engine import create_migration_engine
from db_migration.errors import DatabaseUnavailable, LockTimeout, driver_message
from db_migration.target import MYSQL, SQLITE, Target

LOCK_WAIT_SECONDS = 300.0
_POSTGRES_KEY = 0x666C6F7767617465
_POSTGRES_LOCK_NOT_AVAILABLE = "55P03"
_MYSQL_NAME_LIMIT = 64


@contextmanager
def migration_lock(target: Target, wait_seconds: float = LOCK_WAIT_SECONDS) -> Iterator[None]:
    """Hold the migration lock of ``target``. It ends with the block, and with the process.

    Raises ``LockTimeout`` after ``wait_seconds`` and ``DatabaseUnavailable`` when there is nothing to lock.
    """
    connection = _lock_file(target, wait_seconds) if target.kind == SQLITE else _lock_server(target, wait_seconds)
    try:
        yield
    finally:
        connection.close()


def lock_file_path(target: Target) -> str:
    """Never deleted: two processes could then lock two different files."""
    return f"{os.path.realpath(target.path)}.migrate-lock"


def _timed_out(target: Target, wait_seconds: float) -> LockTimeout:
    return LockTimeout(f"Another process still holds the migration lock of {target.describe()} "
                       f"after {wait_seconds:g} seconds.")


def _lock_file(target: Target, wait_seconds: float) -> sqlite3.Connection:
    path, connection = lock_file_path(target), None
    try:
        connection = sqlite3.connect(path, timeout=wait_seconds, isolation_level=None, check_same_thread=False)
        connection.execute("BEGIN EXCLUSIVE")
        return connection
    except sqlite3.Error as error:
        if connection is not None:
            connection.close()
        if is_sqlite_busy(error):
            raise _timed_out(target, wait_seconds) from None
        raise DatabaseUnavailable(f"Cannot lock {path} ({driver_message(error)})") from error


def is_sqlite_busy(error: BaseException) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _lock_server(target: Target, wait_seconds: float) -> Any:
    engine = create_migration_engine(target)
    connection = None
    try:
        connection = engine.raw_connection()
        cursor = connection.cursor()
        if target.kind == MYSQL:
            cursor.execute("SELECT GET_LOCK(%s, %s)", (_mysql_name(target.database), wait_seconds))
            answer = cursor.fetchone()[0]
            if answer is None:
                raise DatabaseUnavailable(f"The server refused the migration lock of {target.describe()}")
            acquired = answer == 1
        else:
            # 0 would mean no limit.
            cursor.execute("SELECT set_config('lock_timeout', %s, false)", (f"{max(1, round(wait_seconds * 1000))}ms",))
            cursor.execute("SELECT pg_advisory_lock(%s)", (_POSTGRES_KEY,))
            acquired = True
        cursor.close()
        connection.commit()   # the lock belongs to the session; an open transaction could be ended for idling
    except (SQLAlchemyError, engine.dialect.loaded_dbapi.Error, DatabaseUnavailable) as error:
        if connection is not None:
            connection.close()
        if getattr(error, "pgcode", None) == _POSTGRES_LOCK_NOT_AVAILABLE:
            raise _timed_out(target, wait_seconds) from None
        if isinstance(error, DatabaseUnavailable):
            raise
        raise DatabaseUnavailable(f"No migration lock on {target.describe()} ({driver_message(error)})") from error
    if not acquired:
        connection.close()
        raise _timed_out(target, wait_seconds)
    return connection


def _mysql_name(database: str) -> str:
    """Lock names are shared by the whole server, so the name holds the database."""
    name = f"flowgate-migrate:{database}"
    if len(name) > _MYSQL_NAME_LIMIT:
        name = f"flowgate-migrate:{hashlib.sha256(database.encode()).hexdigest()[:40]}"
    return name
