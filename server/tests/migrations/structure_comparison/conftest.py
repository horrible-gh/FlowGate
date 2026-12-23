"""Fixtures of the structure comparison tests: a database made of statements and the target that names it."""
import os

import pytest

from db_migration.target import Target
from testkit import db as testdb


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture
def scratch(empty_database):
    """The empty database of the engine under test; MariaDB is never compared."""
    if empty_database.kind == "mysql":
        pytest.skip("MariaDB databases are not handed over")
    return empty_database


@pytest.fixture
def postgres(scratch):
    if scratch.kind != "postgres":
        pytest.skip("needs --db=postgres")
    return scratch


@pytest.fixture
def filled():
    """``filled(scratch, statements)``: run them and return the target."""
    def fill(scratch, statements) -> Target:
        for statement in statements:
            scratch.execute(statement)
        return target_of(scratch)
    return fill


@pytest.fixture
def contents():
    """``contents(scratch)``: every definition, every row and every sequence, read on a connection of its own."""
    def read(scratch) -> dict:
        tables = scratch.schema()["tables"]
        found = {table: sorted(map(repr, scratch.query(f'SELECT * FROM "{table}"'))) for table in tables}
        if scratch.kind == "sqlite":
            found["definitions"] = scratch.query("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
            return found
        found["schemas"] = scratch.query("SELECT nspname FROM pg_namespace ORDER BY nspname")
        found["definitions"] = scratch.query(
            "SELECT c.oid, c.relname, c.relkind, c.relfilenode, a.attname, a.attnum, a.atttypid, a.attnotnull "
            "FROM pg_class c LEFT JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE c.relnamespace = 'public'::regnamespace ORDER BY c.oid, a.attnum")
        found["constraints"] = scratch.query(
            "SELECT oid, conname, pg_get_constraintdef(oid) AS text FROM pg_constraint "
            "WHERE connamespace = 'public'::regnamespace ORDER BY oid")
        for row in scratch.query("SELECT relname FROM pg_class WHERE relkind = 'S' ORDER BY relname"):
            found[f"sequence {row['relname']}"] = scratch.query(f'SELECT * FROM "{row["relname"]}"')
        return found
    return read
