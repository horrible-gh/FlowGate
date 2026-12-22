"""A new installation on the server of the run, and how that database answers one statement."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from db_migration.engine import create_migration_engine
from db_migration.errors import RevisionFailed, driver_message
from db_migration.revisions import SCRIPT_LOCATION, alembic_config
from db_migration.runner import run_revisions
from db_migration.statements import run_statements
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
CHECK, UNIQUE, FOREIGN_KEY, NOT_NULL = "check", "unique", "foreign key", "not null"
REFUSALS = {
    "mysql": {4025: CHECK, 1062: UNIQUE, 1451: FOREIGN_KEY, 1452: FOREIGN_KEY, 1048: NOT_NULL, 1364: NOT_NULL},
    "postgres": {"23514": CHECK, "23505": UNIQUE, "23503": FOREIGN_KEY, "23502": NOT_NULL},
}


@dataclass(frozen=True)
class Installed:
    kind: str
    target: Target
    engine: Engine
    next_numbers: dict   # read before any test, because a row that is rolled back uses up its number

    def rows(self, sql: str) -> list:
        with self.engine.connect() as connection:
            return connection.exec_driver_sql(sql, execution_options={"no_parameters": True}).fetchall()


@pytest.fixture(scope="session")
def baseline():
    return ScriptDirectory.from_config(alembic_config()).get_revision("baseline").module


@pytest.fixture(scope="session")
def differences() -> dict:
    """``(kind, name) -> reason`` of every difference from PostgreSQL that is allowed on MariaDB."""
    text = (SCRIPT_LOCATION / "baseline" / "mysql" / "differences.txt").read_text(encoding="utf-8")
    lines = [line.split(" | ") for line in text.splitlines() if line and not line.startswith("#")]
    found = {(kind, name): reason for kind, name, reason in lines}
    assert len(found) == len(lines), "a difference is listed twice"
    return found


@pytest.fixture(scope="session")
def read_inputs():
    return lambda name: json.loads((Path(__file__).parent / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def server_kind():
    if KIND == "sqlite":
        pytest.skip("compares the two database servers")
    return KIND


@pytest.fixture(scope="session")
def mariadb(server_kind):
    if server_kind != "mysql":
        pytest.skip("reads the catalog of MariaDB")


@pytest.fixture(scope="session")
def open_empty(server_kind):
    """Opens an empty database of the server; it is dropped at the end of the ``with`` block."""
    return lambda folder: migration_seed.open_scratch(server_kind, folder)


@pytest.fixture(scope="session")
def target_of(server_kind):
    address = testdb.parse_dsn(server_kind, os.environ[testdb.DB_DSN_ENV[server_kind]])
    return lambda scratch: Target(server_kind, **{**address, "database": scratch.database})


def next_numbers(kind, engine) -> dict:
    if kind != "mysql":
        return {}
    with engine.connect() as connection:
        return dict(connection.exec_driver_sql(
            "SELECT table_name, auto_increment FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND auto_increment IS NOT NULL").all())


def every_error(engine, statements) -> list[str]:
    errors = []
    with engine.connect() as connection:
        for statement in statements:
            try:
                run_statements(connection, [statement])
            except DBAPIError as error:
                errors.append(f"{statement[:70]!r}: {driver_message(error)}")
    return errors


@pytest.fixture(scope="session")
def installed(server_kind, open_empty, target_of, baseline, tmp_path_factory):
    folder = tmp_path_factory.mktemp("installed")
    with open_empty(folder) as scratch:
        target = target_of(scratch)
        engine = create_migration_engine(target)
        with limits.session_prep():
            try:
                run_revisions(engine, "baseline")
            except RevisionFailed as failure:
                if server_kind != "mysql":
                    raise
                # MariaDB keeps what ran before the error, so each statement can be tried by itself.
                with open_empty(folder) as spare:
                    errors = every_error(create_migration_engine(target_of(spare)), baseline.statements(server_kind))
                pytest.fail("\n".join([str(failure), *errors]), pytrace=False)
        yield Installed(server_kind, target, engine, next_numbers(server_kind, engine))


@pytest.fixture
def connection(installed):
    """One transaction that is rolled back at the end."""
    with installed.engine.connect() as opened:
        yield opened
        opened.rollback()


def _answer(kind: str, error: DBAPIError) -> str:
    original = error.orig
    if kind == "mysql":
        found, name = REFUSALS[kind].get(original.args[0]), str(original.args[1]).split("`")[1:2]
    else:
        found, name = REFUSALS[kind].get(original.pgcode), [original.diag.constraint_name]
    if found == CHECK:
        return f"{CHECK} {name[0]}"
    return found or driver_message(error)


@pytest.fixture(scope="session")
def attempt(server_kind):
    """Runs one statement: ``accepted``, or what refused it. Undone unless ``keep``."""
    def run(connection, statement, keep=False) -> str:
        savepoint = connection.begin_nested()
        try:
            connection.execute(statement)
        except DBAPIError as error:
            savepoint.rollback()
            return _answer(server_kind, error)
        savepoint.commit() if keep else savepoint.rollback()
        return "accepted"

    return run
