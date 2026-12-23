"""Fixtures of the data comparison tests: a small database of the engine under test, and a copy restored from it."""
import os
import subprocess
from contextlib import ExitStack

import pytest
import sqlalchemy as sa

from db_migration.data_check import compare, save_summary
from db_migration.engine import create_migration_engine
from db_migration.target import Target
from testkit import db as testdb
from testkit.seed import migrations as migration_seed

# Every text the tests store holds it, so it shows where a value got out.
VALUE = "zq7"
COUNTER = {"sqlite": "id INTEGER PRIMARY KEY AUTOINCREMENT", "postgres": "id SERIAL PRIMARY KEY"}


class Database:
    def __init__(self, scratch):
        self.kind = scratch.kind
        if scratch.kind == "sqlite":
            self.target = Target("sqlite", path=str(scratch.path))
        else:
            address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
            self.target = Target(scratch.kind, **{**address, "database": scratch.database})
        self.engine = create_migration_engine(self.target)   # checks no foreign keys on SQLite

    def run(self, *statements):
        with self.engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)

    def add(self, table, *rows):
        with self.engine.begin() as connection:
            connection.execute(sa.insert(sa.table(table, *map(sa.column, rows[0]))), list(rows))

    def value(self, sql):
        with self.engine.connect() as connection:
            return connection.exec_driver_sql(sql).scalar()

    def fill(self):
        self.run("CREATE TABLE parent (id INTEGER PRIMARY KEY, name TEXT)",
                 "CREATE TABLE item (code VARCHAR(20) PRIMARY KEY, parent_id INTEGER, note TEXT, other TEXT, "
                 "amount INTEGER, CONSTRAINT item_parent FOREIGN KEY (parent_id) REFERENCES parent (id))",
                 "CREATE TABLE log (line TEXT, other TEXT)",
                 f"CREATE TABLE counter ({COUNTER[self.kind]}, note TEXT)",
                 "CREATE TABLE migrations (filename VARCHAR(255) PRIMARY KEY)")
        self.add("parent", {"id": 1, "name": "zq7 parent"}, {"id": 2, "name": "zq7 other parent"})
        self.add("item", {"code": "a", "parent_id": 1, "note": "zq7 first", "other": "zq7", "amount": 0},
                 {"code": "b", "parent_id": 1, "note": None, "other": "", "amount": None},
                 {"code": "c", "parent_id": 2, "note": "zq7one", "other": "two", "amount": 3})
        self.add("log", {"line": "zq7 line", "other": "zq7"}, {"line": "zq7 line", "other": "zq7"},
                 {"line": "zq7 last", "other": None})
        self.add("counter", {"note": "zq7"}, {"note": "zq7"})
        self.add("migrations", {"filename": "zq7_001.sql"})


@pytest.fixture
def empty(empty_database):
    if empty_database.kind == "mysql":
        pytest.skip("MariaDB databases are not compared")
    return Database(empty_database)


@pytest.fixture
def database(empty):
    empty.fill()
    return empty


@pytest.fixture
def postgres(database_kind, request):
    if database_kind != "postgres":
        pytest.skip("only PostgreSQL is backed up here")
    return request.getfixturevalue("database")


@pytest.fixture
def latest(database_kind, request):
    """The structure and the first rows of an installation, made by every migration of the product."""
    if database_kind == "mysql":
        pytest.skip("MariaDB databases are not compared")
    return Database(request.getfixturevalue("latest_database"))


@pytest.fixture
def folder(tmp_path):
    """Where the tests let summaries, backups and receipts be written, and nothing else is."""
    path = tmp_path / "files"
    path.mkdir()
    return path


@pytest.fixture
def summary(database, folder):
    return save_summary(database.target, folder / "before.json")


@pytest.fixture
def differences(database, summary):
    """``differences()``: how the database differs from its summary, after a look for values that got out."""
    def find():
        found = compare(summary, database.target).differences
        assert VALUE not in "\n".join(found)
        assert VALUE not in summary.read_text(encoding="utf-8")
        return list(found)
    return find


@pytest.fixture
def restored(tmp_path):
    """``restored(dump)``: a new database with the content of the dump."""
    with ExitStack() as scratches:
        def restore(dump):
            copy = Database(scratches.enter_context(migration_seed.open_scratch("postgres", tmp_path)))
            target = copy.target
            subprocess.run(
                ["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", "-d", target.database, str(dump)],
                env={**os.environ, "PGHOST": target.host, "PGPORT": str(target.port), "PGUSER": target.user,
                     "PGPASSWORD": target.password}, check=True, timeout=60)
            return copy
        yield restore
