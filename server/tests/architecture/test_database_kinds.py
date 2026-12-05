"""The database a run uses: SQLite by default, PostgreSQL or MySQL under ``--all --db=...``."""
import os
import re

import pytest

from flowgate.infra.db.connection import get_store
from testkit import db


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
