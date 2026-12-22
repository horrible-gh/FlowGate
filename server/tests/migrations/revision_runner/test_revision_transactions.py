"""A revision and its version record are applied together or not at all."""
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from db_migration.engine import create_migration_engine
from db_migration.errors import RevisionFailed
from db_migration.runner import apply_revisions, run_revisions
from db_migration.state import State

SERVER = Path(__file__).resolve().parents[3]
FAIL = "raise RuntimeError('stopped on purpose')"
BROKEN = {
    "structure only": ("CREATE TABLE extra (id INTEGER)", "CREATE INDEX idx_extra ON extra (id)"),
    "structure, rows, structure": ("CREATE TABLE extra (id INTEGER)", "UPDATE item SET name = 'changed'",
                                   "ALTER TABLE item ADD COLUMN note VARCHAR(20)"),
}


@pytest.fixture
def scratch(empty_database):
    if empty_database.kind == "mysql":
        pytest.skip("MariaDB cannot undo DDL")
    return empty_database


@pytest.mark.parametrize("statements", BROKEN.values(), ids=BROKEN.keys())
def test_failed_revision_leaves_structure_rows_and_version_as_they_were(scratch, target, folder, judged, contents,
                                                                       statements):
    folder.add_items()
    apply_revisions(judged(target, folder), folder.path)
    before = contents(scratch)
    folder.add("extra", *statements, after="items", then=FAIL)

    with pytest.raises(RevisionFailed, match="stopped on purpose") as failure:
        apply_revisions(judged(target, folder), folder.path)

    assert (failure.value.revision, failure.value.applied, failure.value.exit_code) == ("extra", (), 78)
    assert contents(scratch) == before
    assert before["alembic_version"] == ["{'version_num': 'items'}"]


@pytest.mark.parametrize("statements", BROKEN.values(), ids=BROKEN.keys())
def test_corrected_revision_is_applied_by_the_next_run(scratch, target, folder, judged, statements):
    folder.add_items()
    folder.add("extra", *statements, after="items", then=FAIL)
    with pytest.raises(RevisionFailed) as failure:
        apply_revisions(judged(target, folder), folder.path)
    behind = judged(target, folder)
    folder.add("extra", *statements, after="items")

    applied = apply_revisions(behind, folder.path)

    assert [done.revision for done in failure.value.applied] == ["items"]
    assert (behind.state, behind.version) == (State.BEHIND, "items")
    assert [done.revision for done in applied.revisions] == ["extra"]
    assert judged(target, folder).state is State.CURRENT
    assert "extra" in scratch.schema()["tables"]


def test_failed_first_revision_leaves_an_empty_database(scratch, target, folder, judged):
    folder.add("first", "CREATE TABLE extra (id INTEGER)", then=FAIL)

    with pytest.raises(RevisionFailed):
        apply_revisions(judged(target, folder), folder.path)

    assert judged(target, folder).state is State.EMPTY
    assert set(scratch.schema()["tables"]) <= {"alembic_version"}


def test_first_ddl_of_a_revision_is_inside_a_transaction(sqlite_target, folder, judged):
    folder.add("first", "CREATE TABLE extra (id INTEGER)",
               then="assert op.get_bind().connection.driver_connection.in_transaction")

    apply_revisions(judged(sqlite_target, folder), folder.path)

    assert judged(sqlite_target, folder).state is State.CURRENT


KILLED = """
import sys
from db_migration.engine import create_migration_engine
from db_migration.runner import run_revisions
from db_migration.target import Target
run_revisions(create_migration_engine(Target("sqlite", path=sys.argv[1])), "extra", sys.argv[2])
"""


def test_process_killed_before_the_version_is_recorded_leaves_nothing(sqlite_scratch, sqlite_target, folder, judged,
                                                                     contents):
    folder.add_items()
    apply_revisions(judged(sqlite_target, folder), folder.path)
    before = contents(sqlite_scratch)
    statements = BROKEN["structure, rows, structure"]
    folder.add("extra", *statements, after="items", then="os._exit(9)")

    killed = subprocess.run([sys.executable, "-c", KILLED, sqlite_target.path, str(folder.path)], cwd=SERVER,
                            capture_output=True, text=True, timeout=60)

    assert killed.returncode == 9, killed.stderr[-2000:]
    assert contents(sqlite_scratch) == before
    folder.add("extra", *statements, after="items")
    apply_revisions(judged(sqlite_target, folder), folder.path)
    assert judged(sqlite_target, folder).state is State.CURRENT


@pytest.mark.parametrize("statements", BROKEN.values(), ids=BROKEN.keys())
def test_engine_with_the_driver_defaults_keeps_the_ddl_of_a_failed_revision(sqlite_scratch, sqlite_target, folder,
                                                                           statements):
    """The reason for the engine of its own, and proof that the tests above would notice."""
    folder.add_items()
    folder.add("extra", *statements, after="items", then=FAIL)

    with pytest.raises(RevisionFailed):
        run_revisions(create_engine(f"sqlite:///{sqlite_target.path}"), "extra", folder.path)

    assert "extra" in sqlite_scratch.schema()["tables"]
    assert sqlite_scratch.query("SELECT version_num FROM alembic_version") == [{"version_num": "items"}]


def test_statements_reach_the_driver_as_they_are_written(empty_database, target, folder, judged):
    folder.add_items()
    folder.add("text", "UPDATE item SET name = ':name 100% %s %(x)s ?' WHERE id = 1", after="items")

    apply_revisions(judged(target, folder), folder.path)

    assert empty_database.query("SELECT name FROM item WHERE id = 1") == [{"name": ":name 100% %s %(x)s ?"}]


def test_one_string_is_not_taken_for_a_list_of_statements(sqlite_target, folder, judged):
    folder.add("first", then="run_statements(op.get_bind(), 'CREATE TABLE extra (id INTEGER)')")

    with pytest.raises(RevisionFailed, match="must be a list"):
        apply_revisions(judged(sqlite_target, folder), folder.path)


def test_postgres_connections_give_up_waiting_for_a_table(empty_database, target):
    if empty_database.kind != "postgres":
        pytest.skip("a PostgreSQL setting")

    with create_migration_engine(target).connect() as connection:
        assert connection.exec_driver_sql("SHOW lock_timeout").scalar() == "30s"
        connection.rollback()
        assert connection.exec_driver_sql("SHOW lock_timeout").scalar() == "30s"


def test_only_a_database_with_something_to_apply_is_accepted(sqlite_target, folder, judged):
    folder.add_items()
    apply_revisions(judged(sqlite_target, folder), folder.path)

    with pytest.raises(ValueError, match="CURRENT"):
        apply_revisions(judged(sqlite_target, folder), folder.path)
