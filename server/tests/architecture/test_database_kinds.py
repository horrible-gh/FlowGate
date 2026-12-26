"""The database a run uses (SQLite by default, PostgreSQL or MySQL under ``--db=...``) and the backend on it."""
import re

import pytest

from db_migration.errors import RevisionFailed
from db_migration.revisions import read_revisions
from flowgate.infra.db.connection import get_store
from testkit import db
from testkit.fakes.database_server import BusyPostgres, MysqlTables
from testkit.seed import migrations as migration_seed


def test_run_uses_sqlite_unless_another_database_is_named(monkeypatch):
    monkeypatch.delenv(db.DB_KIND_ENV, raising=False)
    assert db.db_kind() == "sqlite"

    monkeypatch.setenv(db.DB_KIND_ENV, " Postgres ")
    assert db.db_kind() == "postgres"
    monkeypatch.setenv(db.DB_KIND_ENV, "oracle")
    with pytest.raises(ValueError, match="expected one of sqlite, postgres, mysql"):
        db.db_kind()


DSNS = {
    "postgresql://fg:s%40cret@db.example:6543/flowgate": (
        "postgres", {"host": "db.example", "port": 6543, "user": "fg", "password": "s@cret", "database": "flowgate"}),
    "postgres://fg@localhost/flowgate": (
        "postgres", {"host": "localhost", "port": 5432, "user": "fg", "password": "", "database": "flowgate"}),
    "mysql://root:pw@127.0.0.1/fg_admin": (
        "mysql", {"host": "127.0.0.1", "port": 3306, "user": "root", "password": "pw", "database": "fg_admin"}),
}


@pytest.mark.parametrize("dsn", sorted(DSNS))
def test_dsn_is_read_into_connection_fields(dsn):
    kind, fields = DSNS[dsn]

    assert db.parse_dsn(kind, dsn) == fields


@pytest.mark.parametrize("dsn", ["", "localhost/flowgate", "postgresql://localhost", "postgresql://h:port/flowgate"])
def test_dsn_without_a_host_or_a_database_is_rejected(dsn):
    with pytest.raises(ValueError, match="FLOWGATE_PG_TEST_DSN must look like"):
        db.parse_dsn("postgres", dsn)


def test_scratch_database_names_are_unique_and_plain():
    first = db.ServerDatabase("postgres", "postgresql://fg:pw@db.example/admin")
    second = db.ServerDatabase("postgres", "postgresql://fg:pw@db.example/admin")

    assert first.original != second.original and first.original != first.work
    assert all(re.fullmatch(r"fgt_[a-z0-9_]+", name) for name in (first.original, first.work, second.original))


def test_store_of_this_run_is_bound_for_the_selected_database(store):
    assert get_store() is store
    assert store.table_exists("users")
    assert store.dialect == {"sqlite": 1, "mysql": 2, "postgres": 3}[db.db_kind()]


def test_database_of_this_run_has_the_version_a_server_starts_on(store):
    assert store._fetch_all("SELECT version_num FROM alembic_version") == [
        {"version_num": head} for head in read_revisions().heads]


# ── the backend of the product's queries ────────────────────────────────────────────────────────

UNKNOWN_BACKENDS = ["sqlite", "nowhere", "sqloader"]


def is_sqlalchemy(backend) -> bool:
    return type(backend).__name__ == "SQLAlchemyDatabase"


@pytest.mark.parametrize("value, expected", [("", ""), ("  ", ""), ("sqlalchemy", "sqlalchemy"),
                                             (" SQLAlchemy ", "sqlalchemy")])
def test_backend_switch_is_empty_or_a_known_name(monkeypatch, value, expected):
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)
    assert db.product_backend() == expected

    monkeypatch.delenv(db.DB_BACKEND_ENV)
    assert db.product_backend() == ""
    assert db.product_backend(value) == expected


@pytest.mark.parametrize("value", UNKNOWN_BACKENDS)
def test_unknown_backend_is_refused_wherever_product_queries_open_one(monkeypatch, tmp_path, value):
    server = db.ServerDatabase("postgres", "postgresql://fg:pw@db.example/admin")
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)

    with pytest.raises(ValueError, match="FLOWGATE_TEST_DB_BACKEND"):
        db.open_sqlite_backend(tmp_path / "x.db")
    with pytest.raises(ValueError, match="FLOWGATE_TEST_DB_BACKEND"):
        server.open_product_backend("fgt_scratch")


def test_backend_named_by_the_caller_wins_over_the_switch(monkeypatch, tmp_path):
    monkeypatch.setenv(db.DB_BACKEND_ENV, "sqlalchemy")
    assert isinstance(db.open_sqlite_backend(tmp_path / "x.db", ""), db.SqliteBackend)
    monkeypatch.setenv(db.DB_BACKEND_ENV, "")
    assert is_sqlalchemy(db.open_sqlite_backend(tmp_path / "x.db", "sqlalchemy"))


@pytest.mark.parametrize("name", ["", "sqlalchemy"])
@pytest.mark.parametrize("kind, db_type", [("postgres", 3), ("mysql", 2)])
def test_backend_of_a_server_database_is_sqlalchemy_on_the_scratch_database_with_a_small_pool(kind, db_type, name):
    # Nothing is connected: the server does not exist.
    server = db.ServerDatabase(kind, f"{kind}://fg:pw@db.example/admin")
    backend = server.open_product_backend("fgt_scratch", name)

    assert is_sqlalchemy(backend)
    assert (backend._engine.url.host, backend._engine.url.database) == ("db.example", "fgt_scratch")
    assert (backend.db_type, backend.max_parallel_queries) == (db_type, 5)
    if kind == "postgres":
        assert (backend.pool.minconn, backend.pool.maxconn) == (1, 5)


@pytest.mark.parametrize("value", ["", "sqlalchemy"])
def test_store_runs_on_the_chosen_backend(monkeypatch, request, value):
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)
    store = request.getfixturevalue("store")

    assert store.table_exists("users")
    if value or db.db_kind() != "sqlite":
        assert is_sqlalchemy(store._db)
    else:
        assert isinstance(store._db, db.SqliteBackend)


def test_installation_does_not_read_the_switch(monkeypatch, tmp_path):
    monkeypatch.setenv(db.DB_BACKEND_ENV, "nowhere")
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        assert set(scratch.install()) == read_revisions().known

    # Nothing listens on port 1: getting as far as the driver shows that the value was not looked at.
    server = db.ServerDatabase("postgres", "postgresql://fg:pw@127.0.0.1:1/admin")
    with pytest.raises(RevisionFailed):
        server.install("fgt_scratch")


# ── the end of a test on a server database ──────────────────────────────────────────────────────

def test_postgres_database_is_dropped_once_the_sessions_that_came_back_are_cut_off(tmp_path):
    server = BusyPostgres(refusals=2)
    server._create("fgt_scratch")
    backend = db.open_sqlite_backend(tmp_path / "x.db", "sqlalchemy")
    assert backend.fetch_one("SELECT 1 AS answer") == {"answer": 1}

    server.release(backend, "fgt_scratch")

    assert server.sent == ["CREATE"] + ["SELECT", "DROP"] * 3 and server._created == []
    with pytest.raises(RuntimeError, match="the test that used this database has ended"):
        backend.fetch_one("SELECT 1 AS answer")


def test_postgres_database_that_stays_in_use_is_an_error_at_the_test_and_at_the_end_of_the_run(tmp_path):
    from psycopg2 import errors

    server = BusyPostgres(refusals=100)
    server._create("fgt_scratch")

    with pytest.raises(errors.ObjectInUse):
        server.release(db.open_sqlite_backend(tmp_path / "x.db", "sqlalchemy"), "fgt_scratch")
    with pytest.raises(RuntimeError, match="left on the postgres server: fgt_scratch"):
        server.cleanup()

    server.refusals = 0
    server.cleanup()
    assert server._created == []


MYSQL_TABLES = {
    "alembic_version": "CREATE TABLE `alembic_version` (`version_num` varchar(32) NOT NULL) ENGINE=InnoDB",
    "events": "CREATE TABLE `events` (`id` int NOT NULL AUTO_INCREMENT) ENGINE=InnoDB",
    "users": "CREATE TABLE `users` (`user_id` varchar(191) NOT NULL) ENGINE=InnoDB",
}


def test_mysql_tables_a_test_changed_are_the_original_ones_again_after_it(tmp_path):
    server = MysqlTables(MYSQL_TABLES, tmp_path / "x.db")
    server.prepare()
    backend, work = server.checkout()
    tables = server.databases[work]

    backend.execute("CREATE TABLE alembic_version AS SELECT 'another' AS version_num")
    tables["alembic_version"] = "CREATE TABLE `alembic_version` (`version_num` varchar(7) NOT NULL) ENGINE=InnoDB"
    tables["extra"] = "CREATE TABLE `extra` (`id` int) ENGINE=InnoDB"
    tables["events"] = tables["events"] + " AUTO_INCREMENT=12"
    del tables["users"]
    used_events = tables["events"]
    server.release(backend, work)

    assert tables == {**MYSQL_TABLES, "events": used_events}   # a used row counter is no change of the table
    assert server.databases[server.original] == MYSQL_TABLES
    server.checkout()


def test_mysql_tables_are_not_compared_after_a_test_that_only_wrote_rows(tmp_path):
    server = MysqlTables(MYSQL_TABLES, tmp_path / "x.db")
    server.prepare()
    backend, work = server.checkout()
    server.sent.clear()

    backend.fetch_one("SELECT 'DROP TABLE users' AS text")
    server.release(backend, work)

    assert server.sent == []
