"""The engine the revisions run on. The server's engine, its pool and its transactions are not involved."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

from db_migration.target import MYSQL, SQLITE, Target

SQLITE_WAIT_SECONDS = 30.0
POSTGRES_LOCK_WAIT = "30s"


def create_migration_engine(target: Target, *, read_only: bool = False) -> Engine:
    """An engine without a pool; the caller connects and closes.

    With ``read_only`` the database refuses every write and a missing SQLite file is not created.
    """
    if target.kind == SQLITE:
        return _sqlite_engine(target.path, read_only)
    address: dict[str, Any] = {"host": target.host or None, "port": target.port or None,
                               "username": target.user or None, "password": target.password or None,
                               "database": target.database or None}
    if target.kind == MYSQL:
        engine = create_engine(URL.create("mysql+pymysql", **address), poolclass=NullPool, hide_parameters=True,
                               connect_args={"client_flag": 0})
        settings = ["SET SESSION TRANSACTION READ ONLY"] if read_only else []
    else:
        engine = create_engine(URL.create("postgresql+psycopg2", **address), poolclass=NullPool, hide_parameters=True,
                               use_native_hstore=False)
        # Not as a connection option: that would replace PGOPTIONS, which the server's connections obey.
        settings = [f"SET lock_timeout = '{POSTGRES_LOCK_WAIT}'"]
        if read_only:
            settings.append("SET default_transaction_read_only = on")

    @event.listens_for(engine, "connect")
    def apply_settings(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        for statement in settings:
            cursor.execute(statement)
        cursor.close()
        dbapi_connection.commit()   # PostgreSQL drops a SET when its transaction is rolled back

    return engine


def sqlite_address(path: "str | os.PathLike[str]", mode: str) -> str:
    return f"{Path(os.path.realpath(path)).as_uri()}?mode={mode}"


def _sqlite_engine(path: str, read_only: bool) -> Engine:
    # Not mode=ro: it cannot roll back what a killed process left in the journal.
    address = sqlite_address(path, "rw" if read_only else "rwc")

    def connect() -> sqlite3.Connection:
        # The driver opens a transaction for row changes only, so DDL before them would be final at once.
        connection = sqlite3.connect(address, uri=True, timeout=SQLITE_WAIT_SECONDS, isolation_level=None,
                                     check_same_thread=False)
        connection.execute("PRAGMA foreign_keys = OFF")   # has no effect inside a transaction
        if read_only:
            connection.execute("PRAGMA query_only = ON")
        return connection

    engine = create_engine("sqlite+pysqlite://", creator=connect, poolclass=NullPool, hide_parameters=True)

    @event.listens_for(engine, "begin")
    def begin(connection):
        connection.exec_driver_sql("BEGIN" if read_only else "BEGIN IMMEDIATE")

    return engine
