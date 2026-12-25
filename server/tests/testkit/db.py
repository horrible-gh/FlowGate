"""The test database: one installed original per session, a fresh copy of it for every test.

``get_store()`` has no path setting: under ``TESTING=1`` the server builds a store without a
backend. So this module is the single place that points the store at a database: the ``store``
fixture binds a real ``FlowGateStore`` to the test's copy and puts it where ``get_store()`` looks.
Every server module then reads and writes the same real database.

``FLOWGATE_TEST_DB`` (set by ``tools/test_run.py --db=...``) picks the database:

- ``sqlite`` (default): the original is a file; each test gets a file copy.
- ``postgres`` (``FLOWGATE_PG_TEST_DSN``): the original is a scratch database; each test gets
  ``CREATE DATABASE ... TEMPLATE <original>`` and drops it.
- ``mysql`` (``FLOWGATE_MYSQL_TEST_DSN``): MySQL has no template copy, so two scratch databases
  are installed (original and work) and the work tables are refilled from the original per test. When a
  test changed the tables themselves, they are made the original's again at its end.

An original is what the server makes of an empty database: ``install`` runs the same revisions.

A DSN is ``<scheme>://user:password@host:port/database``; the named database is only the place to
connect for creating and dropping the scratch databases, and the user must be allowed to do that.

``FLOWGATE_TEST_DB_BACKEND`` (or ``--db-backend=...``) picks what runs the product's queries on that database:

- empty (default): ``SqliteBackend`` of this module on SQLite, the product's SQLAlchemy backend on the
  server databases.
- ``sqlalchemy``: the product's SQLAlchemy backend on every database.

Only ``ServerDatabase.open_product_backend`` and ``open_sqlite_backend`` read it.
"""
from __future__ import annotations

import itertools
import os
import re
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
QUERIES_DIR = SERVER_DIR / "sql" / "queries"
DB_KIND_ENV = "FLOWGATE_TEST_DB"
DB_DSN_ENV = {"postgres": "FLOWGATE_PG_TEST_DSN", "mysql": "FLOWGATE_MYSQL_TEST_DSN"}
DB_KINDS = ("sqlite", "postgres", "mysql")
DB_BACKEND_ENV = "FLOWGATE_TEST_DB_BACKEND"
DB_BACKENDS = ("sqlalchemy",)
_DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306}
_BUSY_TIMEOUT_SECONDS = 15.0
_DROP_ATTEMPTS = 3   # PostgreSQL itself waits about 5 seconds in each for the sessions to end
_STRUCTURE_STATEMENT = re.compile(r"\s*(CREATE|ALTER|DROP|RENAME)\b", re.IGNORECASE)
_ROW_COUNTER = re.compile(r" AUTO_INCREMENT=\d+")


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


def install(kind: str, **address) -> list[str]:
    """Run the revisions the database lacks, as a start of the server does; returns their names.

    ``address`` is ``path`` for SQLite, else the fields of :func:`parse_dsn`.
    """
    from db_migration.engine import create_migration_engine
    from db_migration.runner import run_revisions
    from db_migration.target import Target

    applied = run_revisions(create_migration_engine(Target(kind, **address)), "head")
    return [step.revision for step in applied]


def take_over(kind: str, **address) -> None:
    """What the first start with revisions does to a complete database of the previous method: record the baseline as
    its version, then run every later revision. ``address`` is as for :func:`install`."""
    from db_migration.legacy import examine, hand_over
    from db_migration.target import Target

    hand_over(examine(Target(kind, **address)).judgement)
    install(kind, **address)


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
    if not product_backend(name):
        return SqliteBackend(path)
    from flowgate.infra.db.sqlalchemy_db import create_database

    return create_database("sqlite3", path=str(path))


# ── PostgreSQL / MySQL ───────────────────────────────────────────────────────

def parse_dsn(kind: str, raw: str) -> dict:
    """``scheme://user:password@host:port/database`` as the fields the drivers take."""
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


def server_host() -> "str | None":
    """The host of the PostgreSQL / MySQL server of this run; None on SQLite."""
    kind = db_kind()
    dsn = os.environ.get(DB_DSN_ENV[kind]) if kind != "sqlite" else None
    return parse_dsn(kind, dsn)["host"] if dsn else None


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


def _refuse_connections(backend) -> None:
    """No new connection through ``backend`` from now on: a closed engine opens one again for a late caller."""
    from sqlalchemy import event

    def refuse(*_connection):
        raise RuntimeError("the test that used this database has ended")

    event.listen(backend._engine, "do_connect", refuse)


class ServerDatabase:
    """Scratch databases on a PostgreSQL or MySQL server: one installed original, a copy per test."""

    def __init__(self, kind: str, dsn: str):
        self.kind = kind
        self.target = parse_dsn(kind, dsn)
        # Unique per session and per xdist worker; only [a-z0-9_], so it is safe inside SQL.
        self.prefix = f"fgt_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self.original = f"{self.prefix}_orig"
        self.work = f"{self.prefix}_work"
        self._created: list[str] = []
        self._work_backend = None
        self._tables: dict[str, str] = {}      # the original's: name -> CREATE TABLE
        self._structure_changed = False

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

    def _drop_unused(self, cursor, database: str) -> None:
        """Cut the sessions off and drop; one that connected in between is cut off again. The last refusal is raised."""
        from psycopg2 import errors

        for attempts_left in reversed(range(_DROP_ATTEMPTS)):
            self._disconnect_others(cursor, database)
            try:
                cursor.execute(f'DROP DATABASE IF EXISTS "{database}"')
                return
            except errors.ObjectInUse:
                if not attempts_left:
                    raise

    def _drop(self, database: str) -> None:
        with self._admin() as cursor:
            if self.kind == "postgres":
                self._drop_unused(cursor, database)
            else:
                cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
        if database in self._created:
            self._created.remove(database)

    def open_product_backend(self, database: str, name: "str | None" = None):
        """The backend for the product's queries on one scratch database (``name`` as for :func:`product_backend`)."""
        product_backend(name)   # both choices are the same backend here; an unknown one is refused
        from flowgate.infra.db.sqlalchemy_db import create_database

        # A small pool: every test opens its own backend and the server allows a fixed number.
        return create_database(self.kind, **{**self.target, "database": database}, max_parallel_queries=5,
                               acquire_timeout=30.0, pool_min=1, pool_max=5)

    def install(self, database: str) -> list[str]:
        """:func:`install` on one scratch database."""
        return install(self.kind, **{**self.target, "database": database})

    def take_over(self, database: str) -> None:
        """:func:`take_over` on one scratch database."""
        take_over(self.kind, **{**self.target, "database": database})

    # table structure of the MySQL work database ------------------------------
    def _structure(self, cursor, database: str) -> dict[str, str]:
        """``CREATE TABLE`` per table, without the row counter a used table carries."""
        cursor.execute("SELECT table_name FROM information_schema.tables "
                       "WHERE table_schema = %s AND table_type = 'BASE TABLE'", (database,))
        found = {}
        for table in sorted(row[0] for row in cursor.fetchall()):
            cursor.execute(f"SHOW CREATE TABLE `{database}`.`{table}`")
            found[table] = _ROW_COUNTER.sub("", cursor.fetchone()[1])
        return found

    def _watch_structure(self, backend) -> None:
        """Note every statement through ``backend`` that may change a table, so other tests cost no comparison."""
        from sqlalchemy import event

        def note(_connection, _cursor, statement, _parameters, _context, _many):
            if _STRUCTURE_STATEMENT.match(statement):
                self._structure_changed = True

        event.listen(backend._engine, "before_cursor_execute", note)

    def _restore_structure(self) -> None:
        """Make the work tables the original's again; the next ``checkout`` fills the ones made anew."""
        with self._admin(self.work) as cursor:
            found = self._structure(cursor, self.work)
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table, statement in found.items():
                if self._tables.get(table) != statement:
                    cursor.execute(f"DROP TABLE `{self.work}`.`{table}`")
            for table, statement in self._tables.items():
                if found.get(table) != statement:
                    cursor.execute(statement)
        self._structure_changed = False

    # session and test life cycle ---------------------------------------------
    def prepare(self) -> None:
        self._create(self.original)
        self.install(self.original)
        if self.kind == "mysql":
            self._create(self.work)
            self.install(self.work)
            with self._admin() as cursor:
                self._tables = self._structure(cursor, self.original)
            self._work_backend = self.open_product_backend(self.work)
            self._watch_structure(self._work_backend)

    def checkout(self, name: "str | None" = None):
        """``(backend, database)`` holding exactly the original's rows.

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
        """The test is over: drop its database, or give the MySQL work database its own tables back."""
        if self.kind == "postgres":
            _refuse_connections(backend)
            _close_backend(backend)
            self._drop(database)
        elif self._structure_changed:
            self._restore_structure()

    def cleanup(self) -> None:
        """Drop every scratch database that is left; the ones that stay are reported after all were tried."""
        if self._work_backend is not None:
            _close_backend(self._work_backend)
            self._work_backend = None
        refused = {}
        for database in list(self._created):
            try:
                self._drop(database)
            except Exception as error:
                refused[database] = error
        if refused:
            raise RuntimeError(f"scratch databases left on the {self.kind} server: "
                               f"{', '.join(refused)}") from next(iter(refused.values()))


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
    """The installed original. Built once per session (per xdist worker) and never opened by a test."""
    path = tmp_path_factory.mktemp("sqlite-template") / "template.db"
    with limits.session_prep():
        install("sqlite", path=str(path))
    return path


@pytest.fixture(scope="session")
def server_database():
    """The installed original on the PostgreSQL / MySQL server of this run (``FLOWGATE_TEST_DB``)."""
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
    """This test's own copy of the installed SQLite database (SQLite runs only)."""
    if db_kind() != "sqlite":
        pytest.skip(f"db_path is a SQLite file; this run uses {db_kind()}")
    path = tmp_path / "flowgate.db"
    shutil.copyfile(request.getfixturevalue("sqlite_template"), path)
    return path


_test_listeners: list[tuple] = []


def listen_until_test_end(engine, event_name: str, listener) -> None:
    """``event.listen`` for one test: ``_bound`` takes the listener off again. On MySQL the next test gets the same
    engine, so a listener that stays would act there too."""
    from sqlalchemy import event

    event.listen(engine, event_name, listener)
    _test_listeners.append((engine, event_name, listener))


def _remove_test_listeners() -> None:
    from sqlalchemy import event

    while _test_listeners:
        event.remove(*_test_listeners.pop())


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
        _remove_test_listeners()
        ai_lifecycle.drain()
        _reset_process_state()


@pytest.fixture
def store_on(request, tmp_path):
    """``with store_on("sqlalchemy") as store``: a new copy of the installed original on that backend.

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
