"""The server start and the readiness check on a real PostgreSQL database with more than one schema.

Runs under ``FLOWGATE_TEST_DB=postgres`` only, each test on a scratch database of its own.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from flowgate.infra.db.migration_renames import RENAMES
from testkit import db
from testkit.seed import migrations as migration_seed

SERVER = Path(__file__).resolve().parents[2]


@pytest.fixture
def scratch(tmp_path):
    if db.db_kind() != "postgres":
        pytest.skip("needs --db=postgres")
    with migration_seed.open_scratch("postgres", tmp_path) as made:
        yield made


@pytest.fixture
def run(scratch, tmp_path):
    """``run("-c", "import config", DB_SCHEMA="app")``: a process with the settings of the scratch database."""
    def start(*command, **environment):
        address = db.parse_dsn("postgres", os.environ[db.DB_DSN_ENV["postgres"]])
        settings = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                    "CONTEXT": "/flowgate", "TESTING": "0", "AUTO_MIGRATION": "true", "DB_BACKEND": "", "DB_PATH": "",
                    "FLOWGATE_STORAGE_DIR": str(tmp_path), "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env"),
                    "DB_TYPE": "postgres", "DB_HOST": address["host"], "DB_PORT": str(address["port"]),
                    "DB_USER": address["user"], "DB_PASSWORD": address["password"], "DB_DATABASE": scratch.database,
                    "DB_SCHEMA": "", "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, *command], cwd=SERVER, env={**os.environ, **settings, **environment},
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=50)
    return start


def tables(scratch) -> list[tuple]:
    rows = scratch.query("SELECT schemaname, tablename FROM pg_catalog.pg_tables "
                         "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2")
    return [(row["schemaname"], row["tablename"]) for row in rows]


def connect_to_app_first(scratch) -> None:
    """New connections to this database are in the schema ``app`` and still find what is in ``public``."""
    scratch.execute("CREATE SCHEMA app")
    scratch.execute(f'ALTER DATABASE "{scratch.database}" SET search_path = app, public')


def target_of(finished) -> str:
    assert "DB target: " in finished.stdout, finished.stdout[-2000:] + finished.stderr[-2000:]
    return next(line for line in finished.stdout.splitlines() if "DB target: " in line).partition("DB target: ")[2]


@pytest.mark.parametrize("backend", ["sqlalchemy", "sqloader"])
def test_other_schema_than_the_configured_one_stops_both_and_writes_nothing(scratch, run, backend):
    started = run("-c", "import config", DB_SCHEMA="app", DB_BACKEND=backend)
    checked = run("check_db_ready.py", "--wait", "600", DB_SCHEMA="app")

    assert (started.returncode, checked.returncode) == (78, 1), started.stderr[-2000:]
    assert "DB_SCHEMA=app, but the connection is in schema public" in started.stdout
    assert "DB_SCHEMA=app, but the connection is in schema public" in checked.stdout
    assert tables(scratch) == []


def test_tables_outside_the_connected_schema_stop_both_and_nothing_is_written(scratch, run):
    scratch.create_ledger([])
    connect_to_app_first(scratch)

    started = run("-c", "import config")
    checked = run("check_db_ready.py", "--wait", "600")

    assert (started.returncode, checked.returncode) == (78, 1), started.stderr[-2000:]
    assert "in schema app, but it finds public.migrations" in started.stdout
    assert tables(scratch) == [("public", "migrations")]


def test_two_schemas_with_tables_are_judged_by_the_connected_one(scratch, run):
    scratch.create_ledger([])
    connect_to_app_first(scratch)
    scratch.execute("SET search_path TO app")
    scratch.create_ledger(sorted(migration_seed.migration_names("postgres")))

    started = run("-c", "import config", DB_SCHEMA="app")
    checked = run("check_db_ready.py", DB_SCHEMA="app")

    assert (started.returncode, checked.returncode) == (0, 0), started.stderr[-2000:] + checked.stdout
    assert target_of(started) == target_of(checked)
    assert target_of(started).endswith(f"/{scratch.database} schema=app")
    assert [name for schema, name in tables(scratch) if schema == "public"] == ["migrations"]


def test_rename_step_leaves_the_schema_that_differs_in_letter_case_alone(scratch, run):
    old, new = RENAMES[-1]
    before = migration_seed.migration_names("postgres") - {new} | {old}
    for schema in ("app", "App"):
        scratch.execute(f'CREATE SCHEMA "{schema}"')
        scratch.execute(f'SET search_path TO "{schema}"')
        scratch.create_ledger(sorted(before))
    scratch.execute(f'ALTER DATABASE "{scratch.database}" SET search_path = "App"')

    started = run("-c", "import config")

    assert started.returncode == 0, started.stderr[-2000:]
    assert target_of(started).endswith(" schema=App")
    applied = {schema: {row["filename"] for row in scratch.query(f'SELECT filename FROM "{schema}".migrations')}
               for schema in ("app", "App")}
    assert applied == {"app": before, "App": migration_seed.migration_names("postgres")}
