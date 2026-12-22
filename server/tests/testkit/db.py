"""The test database: one fully migrated original per session, a fresh copy of it for every test.

``get_store()`` has no path setting: under ``TESTING=1`` the server builds a store without a
backend. So this module is the single place that points the store at a database: the ``store``
fixture binds a real ``FlowGateStore`` to the test's copy and puts it where ``get_store()`` looks.
Every server module then reads and writes the same real database.

``FLOWGATE_TEST_DB`` (set by ``tools/test_run.py --db=...``) picks the database:

- ``sqlite`` (default): the original is a file; each test gets a file copy.
- ``postgres`` (``FLOWGATE_PG_TEST_DSN``): the original is a scratch database migrated by the
  product's migrator; each test gets ``CREATE DATABASE ... TEMPLATE <original>`` and drops it.
- ``mysql`` (``FLOWGATE_MYSQL_TEST_DSN``): MySQL has no template copy, so two scratch databases
  are migrated (original and work) and the work tables are refilled from the original per test.

A DSN is ``<scheme>://user:password@host:port/database``; the named database is only the place to
connect for creating and dropping the scratch databases, and the user must be allowed to do that.
On the server databases the backend is the product's own (``sqloader``), built from the same
configuration shape as ``config.DatabaseSetting``.

``FLOWGATE_TEST_DB_BACKEND`` (or ``--db-backend=...``) picks what runs the product's queries on that database:

- empty (default): ``SqliteBackend`` of this module on SQLite, ``sqloader`` on the server databases.
- ``sqloader``: the product's ``sqloader`` backend on every database, SQLite included.
- ``sqlalchemy``: the product's SQLAlchemy backend on every database.

Only ``ServerDatabase.open_product_backend`` and ``open_sqlite_backend`` read it. The migrations
always run on ``sqloader`` (``ServerDatabase.open_backend``).
"""
from __future__ import annotations

import itertools
import os
import shutil
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

from testkit import ai_lifecycle, ports
from testkit.plugin import limits

SERVER_DIR = Path(__file__).resolve().parents[2]
MIGRATIONS_ROOT = SERVER_DIR / "sql" / "migrations"
MIGRATIONS_DIR = MIGRATIONS_ROOT / "sqlite"
QUERIES_DIR = SERVER_DIR / "sql" / "queries"
DB_KIND_ENV = "FLOWGATE_TEST_DB"
DB_DSN_ENV = {"postgres": "FLOWGATE_PG_TEST_DSN", "mysql": "FLOWGATE_MYSQL_TEST_DSN"}
DB_KINDS = ("sqlite", "postgres", "mysql")
DB_BACKEND_ENV = "FLOWGATE_TEST_DB_BACKEND"
DB_BACKENDS = ("sqloader", "sqlalchemy")
_DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}
_BUSY_TIMEOUT_SECONDS = 15.0


def db_kind() -> str:
    """The database the run was asked to use (``FLOWGATE_TEST_DB``, default sqlite)."""
    kind = (os.environ.get(DB_KIND_ENV) or "sqlite").strip().lower()
    if kind not in DB_KINDS:
        raise ValueError(f"{DB_KIND_ENV}={kind!r}: expected one of {', '.join(DB_KINDS)}")
    return kind


def product_backend(name: "str | None" = None) -> str:
    """The backend for the product's queries: ``name``, else ``FLOWGATE_TEST_DB_BACKEND``; empty is the default one."""
    chosen = ((os.environ.get(DB_BACKEND_ENV) if name is None else name) or "").strip().lower()
    if chosen and chosen not in DB_BACKENDS:
        raise ValueError(f"{DB_BACKEND_ENV}={chosen!r}: expected empty or one of {', '.join(DB_BACKENDS)}")
    return chosen


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def build_template(path: Path) -> Path:
    """Apply every migration in order to a new file; any migration error propagates."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        for migration in migration_files():
            conn.executescript(migration.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    return path


class _Transaction:
    """Transaction handle with the surface ``FlowGateStore`` uses (execute / fetchone / fetchall)."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.cursor = None

    def execute(self, sql, params=None):
        self.cursor = self.conn.execute(sql, params or [])
        return self.cursor

    def fetchone(self):
        row = self.cursor.fetchone() if self.cursor is not None else None
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()] if self.cursor is not None else []


class SqliteBackend:
    """File-backed backend shaped like the product's: a fresh connection per call and per transaction."""

    def __init__(self, path):
        from flowgate.infra.db import dialect

        self.path = str(path)
        self.db_type = dialect.SQLITE

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def begin_transaction(self):
        conn = self._connect()
        try:
            try:
                yield _Transaction(conn)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        finally:
            conn.close()

    def execute(self, sql, params=None):
        conn = self._connect()
        try:
            conn.execute(sql, params or [])
            conn.commit()
        finally:
            conn.close()

    def commit(self) -> None:
        """Every call commits on its own connection."""

    def fetch_one(self, sql, params=None):
        conn = self._connect()
        try:
            row = conn.execute(sql, params or []).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def fetch_all(self, sql, params=None):
        conn = self._connect()
        try:
            return [dict(row) for row in conn.execute(sql, params or []).fetchall()]
        finally:
            conn.close()


def open_sqlite_backend(path, name: "str | None" = None):
    """The backend for the product's queries on one SQLite file (``name`` as for :func:`product_backend`)."""
    chosen = product_backend(name)
    if not chosen:
        return SqliteBackend(path)
    if chosen == "sqlalchemy":
        from flowgate.infra.db.sqlalchemy_db import create_database

        return create_database("sqlite3", path=str(path))
    from sqloader.init import database_init

    backend, _queries, _migrator = database_init({
        "type": "sqlite3", "placeholder": "?", "sqlite3": {"db_name": str(path), "log": False},
        "service": {"sqloder": str(QUERIES_DIR)}})
    return backend


# ── PostgreSQL / MySQL ───────────────────────────────────────────────────────

def parse_dsn(kind: str, raw: str) -> dict:
    """``scheme://user:password@host:port/database`` as the fields the drivers and sqloader take."""
    parts = urlsplit((raw or "").strip())
    database = unquote(parts.path.lstrip("/"))
    try:
        port = parts.port
    except ValueError:
        port = -1
    if not parts.scheme or not parts.hostname or not database or port == -1:
        raise ValueError(f"{DB_DSN_ENV[kind]} must look like {kind}://user:password@host:port/database")
    return {"host": parts.hostname, "port": port or _DEFAULT_PORTS[kind], "user": unquote(parts.username or ""),
            "password": unquote(parts.password or ""), "database": database}


def backend_config(kind: str, target: dict, database: str, migrate: bool = False) -> dict:
    """The ``sqloader`` configuration ``config.DatabaseSetting`` builds, for one scratch database."""
    connection = {"host": target["host"], "port": target["port"], "user": target["user"],
                  "password": target["password"], "database": database, "log": False,
                  "max_parallel_queries": 5, "acquire_timeout": 30.0}
    if kind == "postgres":
        # A small pool: every test opens its own backend and the server allows a fixed number.
        connection.update({"schema": "public", "pool_min": 1, "pool_max": 5,
                           "max_lifetime": None, "max_idle": None})
    else:
        connection["schema"] = ""
    config = {"type": kind, "placeholder": "?", kind: connection, "service": {"sqloder": str(QUERIES_DIR)}}
    if migrate:
        config["migration"] = {"auto_migration": True, "migration_path": str(MIGRATIONS_ROOT / kind)}
    return config


def _close_backend(backend) -> None:
    """Give the connections back; the wrapper types name this differently."""
    for name in ("close_all", "close_pool", "close", "dispose"):
        closer = getattr(backend, name, None)
        if callable(closer):
            try:
                closer()
            except Exception:
                pass
            return


class ServerDatabase:
    """Scratch databases on a PostgreSQL or MySQL server: one migrated original, a copy per test."""

    def __init__(self, kind: str, dsn: str):
        self.kind = kind
        self.target = parse_dsn(kind, dsn)
        # Unique per session and per xdist worker; only [a-z0-9_], so it is safe inside SQL.
        self.prefix = f"fgt_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self.original = f"{self.prefix}_orig"
        self.work = f"{self.prefix}_work"
        self._created: list[str] = []
        self._work_backend = None
        self._tables: list[str] = []

    # administration ----------------------------------------------------------
    @contextmanager
    def _admin(self, database: "str | None" = None):
        """An autocommit driver connection (CREATE / DROP DATABASE cannot run in a transaction)."""
        target, name = self.target, database or self.target["database"]
        if self.kind == "postgres":
            import psycopg2

            conn = psycopg2.connect(host=target["host"], port=target["port"], user=target["user"],
                                    password=target["password"], dbname=name)
            conn.autocommit = True
        else:
            import pymysql

            conn = pymysql.connect(host=target["host"], port=target["port"], user=target["user"],
                                   password=target["password"], database=name, charset="utf8mb4",
                                   autocommit=True)
        try:
            cursor = conn.cursor()
            try:
                yield cursor
            finally:
                cursor.close()
        finally:
            conn.close()

    def _disconnect_others(self, cursor, database: str) -> None:
        """PostgreSQL copies or drops a database only when nobody else is connected to it.

        Client sessions only: PostgreSQL ends an autovacuum worker itself, and a plain role may not.
        """
        cursor.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s "
                       "AND pid <> pg_backend_pid() AND backend_type = 'client backend'", (database,))

    def _create(self, database: str, template: "str | None" = None) -> None:
        with self._admin() as cursor:
            if self.kind == "postgres":
                if template:
                    self._disconnect_others(cursor, template)
                    cursor.execute(f'CREATE DATABASE "{database}" TEMPLATE "{template}"')
                else:
                    cursor.execute(f'CREATE DATABASE "{database}"')
            else:
                cursor.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4")
        self._created.append(database)

    def _drop(self, database: str) -> None:
        with self._admin() as cursor:
            if self.kind == "postgres":
                self._disconnect_others(cursor, database)
                cursor.execute(f'DROP DATABASE IF EXISTS "{database}"')
            else:
                cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
        if database in self._created:
            self._created.remove(database)

    def open_backend(self, database: str):
        """The product's backend for one scratch database."""
        from sqloader.init import database_init

        backend, _queries, _migrator = database_init(backend_config(self.kind, self.target, database))
        return backend

    def open_product_backend(self, database: str, name: "str | None" = None):
        """The backend for the product's queries on one scratch database (``name`` as for :func:`product_backend`)."""
        if product_backend(name) != "sqlalchemy":
            return self.open_backend(database)
        from flowgate.infra.db.sqlalchemy_db import create_database

        connection = backend_config(self.kind, self.target, database)[self.kind]
        del connection["schema"], connection["log"]
        return create_database(self.kind, **connection)

    def _migrate(self, database: str) -> None:
        """Apply every migration with the product's migrator, as ``config.DatabaseSetting`` does."""
        from sqloader.migrator import DatabaseMigrator

        backend = self.open_backend(database)
        try:
            DatabaseMigrator(backend, str(MIGRATIONS_ROOT / self.kind), False).apply_migrations()
        finally:
            _close_backend(backend)

    # session and test life cycle ---------------------------------------------
    def prepare(self) -> None:
        self._create(self.original)
        self._migrate(self.original)
        if self.kind == "mysql":
            self._create(self.work)
            self._migrate(self.work)
            with self._admin() as cursor:
                cursor.execute("SELECT table_name FROM information_schema.tables "
                               "WHERE table_schema = %s AND table_type = 'BASE TABLE'", (self.original,))
                self._tables = sorted(row[0] for row in cursor.fetchall())
            self._work_backend = self.open_product_backend(self.work)

    def checkout(self, name: "str | None" = None):
        """``(backend, database)`` holding exactly the migrated original's rows.

        ``name`` is as for :func:`product_backend`; the one MySQL work backend is opened before and ignores it.
        """
        if self.kind == "postgres":
            database = f"{self.prefix}_{uuid.uuid4().hex[:10]}"
            self._create(database, template=self.original)
            return self.open_product_backend(database, name), database
        with self._admin(self.work) as cursor:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in self._tables:
                cursor.execute(f"TRUNCATE TABLE `{self.work}`.`{table}`")
                cursor.execute(f"INSERT INTO `{self.work}`.`{table}` SELECT * FROM `{self.original}`.`{table}`")
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        return self._work_backend, self.work

    def release(self, backend, database: str) -> None:
        if self.kind == "postgres":
            _close_backend(backend)
            self._drop(database)

    def cleanup(self) -> None:
        if self._work_backend is not None:
            _close_backend(self._work_backend)
            self._work_backend = None
        for database in list(self._created):
            try:
                self._drop(database)
            except Exception:
                pass   # a leftover scratch database must not hide the test results


def _reset_process_state() -> None:
    """Drop in-process state that is keyed to the previous test's database."""
    from flowgate.account.identity.auth import cache as auth_cache
    from flowgate.account.identity.rbac import permission
    from flowgate.infra.db import meta_cache

    ai_lifecycle.reset()
    auth_cache.invalidate_everything()
    permission.invalidate_all()
    meta_cache.clear_all()
    # The Group lock registers this process as a server instance in the database on first use.
    registry = sys.modules.get("flowgate.infra.git.locks.instance_registry")
    if registry is not None:
        registry.shutdown()


@pytest.fixture(scope="session")
def sqlite_template(tmp_path_factory) -> Path:
    """The migrated original. Built once per session (per xdist worker) and never opened by a test."""
    with limits.session_prep():
        return build_template(tmp_path_factory.mktemp("sqlite-template") / "template.db")


@pytest.fixture(scope="session")
def server_database():
    """The migrated original on the PostgreSQL / MySQL server of this run (``FLOWGATE_TEST_DB``)."""
    kind = db_kind()
    if kind == "sqlite":
        pytest.fail("server_database is only for FLOWGATE_TEST_DB=postgres|mysql", pytrace=False)
    dsn = os.environ.get(DB_DSN_ENV[kind])
    if not dsn:
        pytest.fail(f"{DB_KIND_ENV}={kind} needs {DB_DSN_ENV[kind]}", pytrace=False)
    database = ServerDatabase(kind, dsn)
    try:
        with limits.session_prep():
            database.prepare()
        yield database
    finally:
        database.cleanup()


@pytest.fixture
def db_path(request, tmp_path) -> Path:
    """This test's own copy of the migrated SQLite database (SQLite runs only)."""
    if db_kind() != "sqlite":
        pytest.skip(f"db_path is a SQLite file; this run uses {db_kind()}")
    path = tmp_path / "flowgate.db"
    shutil.copyfile(request.getfixturevalue("sqlite_template"), path)
    return path


@contextmanager
def _bound(backend, patch):
    """A real ``FlowGateStore`` on ``backend``; ``get_store()`` returns it everywhere until ``patch`` is undone."""
    from flowgate.infra.db import connection

    bound = connection.FlowGateStore()
    bound._db = backend
    patch.setattr(connection, "STORE", bound)
    _reset_process_state()
    ports.connect()
    ports.mark_installed()
    try:
        yield bound
    finally:
        ai_lifecycle.drain()
        _reset_process_state()


@pytest.fixture
def store_on(request, tmp_path):
    """``with store_on("sqlalchemy") as store``: a new copy of the migrated original on that backend.

    For a test that compares backends: each block has its own database and storage folder. One block at a time.
    """
    kind = db_kind()
    if kind == "mysql":
        pytest.skip("MySQL runs have one work database, not a copy per store")
    numbers = itertools.count(1)

    @contextmanager
    def open_store(name: str):
        folder = tmp_path / f"copy{next(numbers)}"
        (folder / "storage").mkdir(parents=True)
        if kind == "sqlite":
            shutil.copyfile(request.getfixturevalue("sqlite_template"), folder / "flowgate.db")
            backend = open_sqlite_backend(folder / "flowgate.db", name)
        else:
            server = request.getfixturevalue("server_database")
            backend, database = server.checkout(name)
        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("FLOWGATE_STORAGE_DIR", str(folder / "storage"))
                with _bound(backend, patch) as bound:
                    yield bound
        finally:
            if kind == "sqlite":
                _close_backend(backend)
            else:
                server.release(backend, database)

    return open_store


@pytest.fixture
def store(request, storage_root, monkeypatch):
    """The real ``FlowGateStore`` on this test's database; ``get_store()`` returns it everywhere."""
    kind = db_kind()
    database = name = None
    if kind == "sqlite":
        backend = open_sqlite_backend(request.getfixturevalue("db_path"))
    else:
        database = request.getfixturevalue("server_database")
        backend, name = database.checkout()
    try:
        with _bound(backend, monkeypatch) as bound:
            yield bound
    finally:
        if database is not None:
            database.release(backend, name)
        else:
            _close_backend(backend)
