"""A server start on a database of the previous method: taken over as it is, or left alone with a message."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

from db_migration.engine import create_migration_engine
from db_migration.legacy import BRIDGE_VERSION, examine, hand_over
from db_migration.revisions import read_revisions
from db_migration.runner import apply_revisions
from db_migration.state import State
from flowgate.flow.card.settings import fields, run_defaults
from flowgate.infra.db.backfills.card_run_time_backfill import run_card_run_time_backfill
from flowgate.infra.db.backfills.register_context_failure_backfill import run_register_context_failure_backfill
from flowgate.infra.db.backfills.rejection_id_backfill import run_rejection_id_backfill

SERVER = Path(__file__).resolve().parents[3]
ENTRYPOINT = SERVER.parent / "deploy" / "docker-entrypoint.sh"
STAMP = "2026-01-01T00:00:00Z"
UNCHANGED = ((), ())
UPGRADE = "python db_migrate.py upgrade"
# What the three repairs write, without the times of the run and the row numbers.
REPAIRED = {
    "rejections": "SELECT doc_id, rejection_history FROM documents WHERE rejection_history IS NOT NULL ORDER BY doc_id",
    "failures": "SELECT run_id, correlation_id, boundary, recorded_at, project_run, group_run, doc_ref_run, status, turn, "
                "reason, notes FROM register_context_failures ORDER BY correlation_id",
    "run times": "SELECT group_id, node_key, field, value_json, updated_by, value_source FROM graph_node_settings "
                 "ORDER BY group_id, node_key, field",
    "versions": "SELECT group_id, node_key, version FROM graph_node_settings_version ORDER BY group_id, node_key",
}


@pytest.fixture
def environment(old, tmp_path):
    """What a server process on ``old`` gets."""
    target = old.target
    settings = {"ALLOWED_ORIGIN": "http://localhost", "SECRET_KEY": "start-test-secret-key-of-32-chars",
                "CONTEXT": "/flowgate", "TESTING": "0", "AUTO_MIGRATION": "true", "DB_ALLOWED_NEWER_REVISION": "",
                "FLOWGATE_STORAGE_DIR": str(tmp_path), "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env"),
                "DB_TYPE": target.kind, "DB_PATH": target.path, "DB_HOST": target.host, "DB_PORT": str(target.port),
                "DB_USER": target.user, "DB_PASSWORD": target.password, "DB_DATABASE": target.database, "DB_SCHEMA": "",
                "PYTHONIOENCODING": "utf-8"}
    return {**os.environ, **settings}


@pytest.fixture
def start(environment):
    """``start(AUTO_MIGRATION="false")``: a server process on ``old``; ``command`` runs something else there."""
    def run(*command, **changed):
        return subprocess.run([sys.executable, *(command or ("-c", "import config"))], cwd=SERVER,
                              env={**environment, **changed}, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=100)

    return run


@pytest.fixture
def container(environment, tmp_path):
    """``container(name)``: the entrypoint of the image on ``old``, told to create the administrator ``name``.

    Returns the finished process and whether it got as far as the command that serves.
    """
    if os.name == "nt":
        pytest.skip("the entrypoint needs a POSIX shell")
    tools = tmp_path / "bin"
    tools.mkdir()
    python = tools / "python"   # a link would lose the packages of the virtual environment
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)

    def run(name):
        served = tmp_path / f"served-{name}"
        finished = subprocess.run(
            ["sh", str(ENTRYPOINT), "touch", str(served)], cwd=SERVER, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=100,
            env={**environment, "PATH": os.pathsep.join([str(tools), os.environ["PATH"]]),
                 "FLOWGATE_SERVER_DIR": str(SERVER), "FLOWGATE_ADMIN_USERNAME": name, "FLOWGATE_ADMIN_EMAIL": "",
                 "FLOWGATE_ADMIN_PASSWORD": "Container-test-1!"})
        return finished, served.exists()

    return run


def assert_started(finished) -> None:
    assert finished.returncode == 0, finished.stdout[-2000:] + finished.stderr[-2000:]


def assert_untouched(old) -> None:
    """Only the lock leaves a file, and only beside a SQLite database."""
    assert (old.changes(), old.versions()) == (UNCHANGED, None)
    assert old.files() == ([".migrate-lock"] if old.kind == "sqlite" else [])


def insert(database, table, **values) -> None:
    with create_migration_engine(database.target).begin() as connection:
        connection.execute(sa.insert(sa.table(table, *map(sa.column, values))), values)


def add_rows_to_repair(database) -> None:
    scratch = database.scratch
    scratch.execute("UPDATE documents SET rejection_history = ? WHERE doc_id = ?",
                    [json.dumps([{"rejected_at": STAMP, "reason": "Unclear"}]), "d_first"])
    scratch.add_group("p_old", "g_old", "OPEN")
    scratch.add_ai_run("p_old", "g_old", "run_old", provider_name="Provider", reached_doc_ids=[], finished_at=STAMP)
    scratch.execute("UPDATE ai_invoke_runs SET register_errors = ? WHERE run_id = ?",
                    [json.dumps([{"status": 403, "reason": "mismatch", "turn": 2}]), "run_old"])
    insert(database, "graph_drafts", group_id="g_old", draft_version=1, created_at=STAMP, updated_at=STAMP)
    for ordinal, (node_type, doc_type) in enumerate([("document", "T"), ("exec", None), ("gate", None)]):
        insert(database, "graph_draft_nodes", group_id="g_old", node_key=f"card-{ordinal}", ordinal=ordinal,
               node_type=node_type, doc_type=doc_type, label="Card")


def repaired_rows(database) -> dict:
    return {name: database.scratch.query(sql) for name, sql in REPAIRED.items()}


def changes_of_the_revisions(database) -> tuple:
    """What the handover and every revision after it change, without a server."""
    database.remember()
    hand_over(examine(database.target).judgement)
    behind = examine(database.target).judgement
    if behind.state is State.BEHIND:
        apply_revisions(behind)
    return database.changes()


def test_one_start_takes_a_complete_database_to_the_newest_version_and_a_restart_applies_nothing(
        original, copy_of, old, start):
    differences, allowed = changes_of_the_revisions(copy_of(original))
    old.remember()

    first = start()
    changes, versions, files = old.changes(), old.versions(), old.files()
    second, ready = start(), start("check_db_ready.py")

    for finished in (first, second, ready):
        assert_started(finished)
    assert sorted(changes[0]) == sorted([*differences, "table totp_auth: only in the database"])
    assert changes[1] == allowed == ("alembic_version",)
    assert versions == list(read_revisions().heads)
    assert "previous method, every file applied" in first.stdout and "previous method" not in second.stdout
    assert (old.changes(), old.versions(), old.files()) == (changes, versions, files)


def test_one_missing_file_stops_the_start_and_leaves_the_database_alone(old, start):
    name = sorted(old.scratch.applied_files())[-1]
    old.forget(name)
    old.remember()

    stopped = start()

    assert stopped.returncode == 78, stopped.stderr[-2000:]
    assert name in stopped.stdout and f"Start the server once with {BRIDGE_VERSION}" in stopped.stdout
    assert_untouched(old)


def accounts(old, name) -> int:
    return len(old.scratch.query("SELECT user_id FROM users WHERE username = ?", [name]))


def test_container_on_an_incomplete_database_creates_no_account_and_serves_nothing(old, container):
    name = sorted(old.scratch.applied_files())[-1]
    old.forget(name)
    old.remember()

    stopped, served = container("admin_new")

    assert (stopped.returncode, served) == (78, False), stopped.stdout[-2000:] + stopped.stderr[-2000:]
    assert name in stopped.stdout and f"Start the server once with {BRIDGE_VERSION}" in stopped.stdout
    assert accounts(old, "admin_new") == 0
    assert_untouched(old)


def test_container_creates_the_account_on_a_ready_database_only_and_ends_with_the_code_of_the_start(old, container):
    started, served = container("admin_first")
    assert_started(started)
    assert served and accounts(old, "admin_first") == 1

    old.scratch.execute("DROP TABLE totp_auth")
    old.scratch.execute("CREATE VIEW totp_auth AS SELECT 'user' AS user_id")
    stopped, served = container("admin_second")

    assert (stopped.returncode, served) == (1, False), stopped.stdout[-2000:] + stopped.stderr[-2000:]
    assert "2FA initialization failed" in stopped.stdout
    assert accounts(old, "admin_second") == 0


def test_without_auto_migration_the_handover_waits_for_the_command(old, start):
    old.remember()

    stopped = start(AUTO_MIGRATION="false")

    assert stopped.returncode == 78, stopped.stderr[-2000:]
    assert UPGRADE in stopped.stdout
    assert_untouched(old)

    upgraded = start("db_migrate.py", "upgrade", AUTO_MIGRATION="false")
    assert_started(upgraded)
    assert_started(start(AUTO_MIGRATION="false"))


def test_other_structure_stops_the_start_and_the_log_shows_the_first_differences(old, start):
    for number in range(60):
        old.scratch.execute(f"CREATE TABLE extra_{number} (id INTEGER)")
    old.remember()

    stopped = start()

    assert stopped.returncode == 78, stopped.stderr[-2000:]
    lines = stopped.stdout.splitlines()
    first = [line.startswith("Differences from the baseline: ") for line in lines].index(True) + 1
    total = int(lines[first - 1].rpartition(" ")[2])
    assert total >= 60
    assert all("extra_" in line for line in lines[first:first + 50])
    assert lines[first + 50] == f"  ... and {total - 50} more. All of them: python db_migrate.py check"
    assert_untouched(old)


def test_repairs_of_a_start_write_what_they_write_outside_a_start(original, copy_of, old, start):
    before = copy_of(original)
    for database in (before, old):
        add_rows_to_repair(database)
    backend = before.scratch.product_backend()
    repaired = (run_rejection_id_backfill(backend), run_register_context_failure_backfill(backend),
                run_card_run_time_backfill(backend, fields, run_defaults)["cards"])
    assert min(repaired) > 0, repaired
    expected = repaired_rows(before)
    assert all(expected.values()), expected

    assert_started(start())
    first = repaired_rows(old)
    assert_started(start(AUTO_MIGRATION="false"))

    assert first == expected
    assert repaired_rows(old) == expected
