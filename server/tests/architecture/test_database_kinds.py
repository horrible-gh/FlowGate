"""The database a run uses (SQLite by default, PostgreSQL or MySQL under ``--db=...``) and the backend on it."""
import os
import re

import pytest

from flowgate.infra.db.connection import get_store
from testkit import db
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


@pytest.mark.parametrize("kind", ["postgres", "mysql"])
def test_backend_configuration_names_the_scratch_database_and_the_migrations_of_its_kind(kind):
    target = db.parse_dsn(kind, f"{kind}://fg:pw@db.example/admin")

    plain = db.backend_config(kind, target, "fgt_scratch")
    migrating = db.backend_config(kind, target, "fgt_scratch", migrate=True)

    assert plain["type"] == kind and plain["placeholder"] == "?"
    assert plain[kind]["database"] == "fgt_scratch" and plain[kind]["host"] == "db.example"
    assert "migration" not in plain
    folder = migrating["migration"]["migration_path"]
    assert folder == str(db.MIGRATIONS_ROOT / kind) and migrating["migration"]["auto_migration"] is True
    assert len(list((db.MIGRATIONS_ROOT / kind).glob("*.sql"))) > 100
    assert os.path.isdir(plain["service"]["sqloder"])


def test_scratch_database_names_are_unique_and_plain():
    first = db.ServerDatabase("postgres", "postgresql://fg:pw@db.example/admin")
    second = db.ServerDatabase("postgres", "postgresql://fg:pw@db.example/admin")

    assert first.original != second.original and first.original != first.work
    assert all(re.fullmatch(r"fgt_[a-z0-9_]+", name) for name in (first.original, first.work, second.original))


def test_store_of_this_run_is_bound_for_the_selected_database(store):
    assert get_store() is store
    assert store.table_exists("users")
    assert store.dialect == {"sqlite": 1, "mysql": 2, "postgres": 3}[db.db_kind()]


# ── the backend of the product's queries, and the one of the migrations ─────────────────────────

UNKNOWN_BACKENDS = ["sqlite", "nowhere"]


def is_sqloader(backend) -> bool:
    return type(backend).__module__.split(".")[0] == "sqloader"


def is_sqlalchemy(backend) -> bool:
    return type(backend).__name__ == "SQLAlchemyDatabase"


@pytest.mark.parametrize("value, expected", [("", ""), ("  ", ""), ("sqloader", "sqloader"), (" SQLoader ", "sqloader"),
                                             ("sqlalchemy", "sqlalchemy"), (" SQLAlchemy ", "sqlalchemy")])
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


@pytest.mark.parametrize("name, is_named", [("sqloader", is_sqloader), ("sqlalchemy", is_sqlalchemy)])
def test_backend_named_by_the_caller_wins_over_the_switch(monkeypatch, tmp_path, name, is_named):
    monkeypatch.setenv(db.DB_BACKEND_ENV, "sqloader")
    assert isinstance(db.open_sqlite_backend(tmp_path / "x.db", ""), db.SqliteBackend)
    monkeypatch.setenv(db.DB_BACKEND_ENV, "")
    assert is_named(db.open_sqlite_backend(tmp_path / "x.db", name))


@pytest.mark.parametrize("kind, db_type", [("postgres", 3), ("mysql", 2)])
def test_sqlalchemy_backend_of_a_server_database_has_the_limits_of_the_configuration(kind, db_type):
    # Nothing is connected: the server does not exist.
    server = db.ServerDatabase(kind, f"{kind}://fg:pw@db.example/admin")
    backend = server.open_product_backend("fgt_scratch", "sqlalchemy")

    assert is_sqlalchemy(backend)
    assert (backend.db_type, backend.max_parallel_queries) == (db_type, 5)
    if kind == "postgres":
        assert (backend.pool.minconn, backend.pool.maxconn) == (1, 5)


@pytest.mark.parametrize("value", ["", "sqloader", "sqlalchemy"])
def test_store_runs_on_the_chosen_backend(monkeypatch, request, value):
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)
    store = request.getfixturevalue("store")

    assert store.table_exists("users")
    if value == "sqlalchemy" and db.db_kind() != "mysql":   # the one MySQL work backend is opened before this test
        assert is_sqlalchemy(store._db)
    elif value or db.db_kind() != "sqlite":
        assert is_sqloader(store._db)
    else:
        assert isinstance(store._db, db.SqliteBackend)


@pytest.mark.parametrize("value", ["", "sqloader", "sqlalchemy", *UNKNOWN_BACKENDS])
def test_sqlite_migrations_run_on_sqloader_whatever_the_switch_says(monkeypatch, tmp_path, value):
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        assert is_sqloader(scratch._backend())


@pytest.mark.parametrize("value", ["", "sqloader", "sqlalchemy", *UNKNOWN_BACKENDS])
def test_server_migrations_do_not_read_the_switch(monkeypatch, value):
    # Nothing listens on port 1: getting as far as the driver shows that the value was not looked at.
    server = db.ServerDatabase("postgres", "postgresql://fg:pw@127.0.0.1:1/admin")
    monkeypatch.setenv(db.DB_BACKEND_ENV, value)

    with pytest.raises(Exception) as refused:
        server.open_backend("fgt_scratch")
    assert type(refused.value).__module__.split(".")[0] == "psycopg2"


def test_server_migrations_run_on_sqloader(monkeypatch, request):
    if db.db_kind() == "sqlite":
        pytest.skip("needs --db=postgres|mysql")
    server = request.getfixturevalue("server_database")
    monkeypatch.setenv(db.DB_BACKEND_ENV, "nowhere")
    backend = server.open_backend(server.original)
    try:
        assert is_sqloader(backend)
    finally:
        db._close_backend(backend)
