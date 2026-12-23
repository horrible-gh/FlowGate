"""``tools/migrate_data.py``: the rows of a SQLite database move to PostgreSQL, or the target stays as it is."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

from db_migration.engine import create_migration_engine
from db_migration.legacy import BASELINE, examine
from db_migration.revisions import read_revisions
from db_migration.runner import apply_revisions, run_revisions
from db_migration.target import Target
from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed.migrations_probe import insert_row
from tools import migrate_data as tool

SERVER = Path(__file__).resolve().parents[2]
STAMP = "2026-01-01T00:00:00Z"
NOT_COPIED = {"alembic_version", "migrations"}
OF_THE_SOURCE = "version_of_the_source"
LOADED = """
import sys
from tools import migrate_data
print("LOADED", *sorted({"config", "flowgate", "sqloader"} & set(sys.modules)))
"""


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def install(scratch) -> None:
    apply_revisions(examine(target_of(scratch)).judgement)


def add_agent(scratch, agent_id, enabled) -> None:
    values = {"agent_id": agent_id, "name": agent_id, "enabled": enabled, "location": "local", "created_at": STAMP,
              "updated_at": STAMP}
    with create_migration_engine(target_of(scratch)).begin() as connection:
        connection.execute(sa.insert(sa.table("agents", *map(sa.column, values))), values)


def rows_of(scratch, table) -> list:
    """The rows in an order of their own; a boolean counts as the 0 or 1 that SQLite stores."""
    return sorted(repr({name: int(value) if isinstance(value, bool) else value for name, value in row.items()})
                  for row in scratch.query(f'SELECT * FROM "{table}"'))


def names_in(scratch, table, column) -> list:
    return sorted(row[column] for row in scratch.query(f"SELECT {column} FROM {table}"))


def tables_that_differ(source, scratch) -> set:
    tables = set(source.schema()["tables"]) - NOT_COPIED
    assert tables == set(scratch.schema()["tables"]) - NOT_COPIED
    return {table for table in tables if rows_of(source, table) != rows_of(scratch, table)}


def add_git_state(scratch, group_id, status, merge_id=None) -> None:
    insert_row(scratch, "group_git_state", {
        "group_id": group_id, "project_id": "p_moved", "branch": f"branch_{group_id}", "worktree_registered": 1,
        "status": status, "merge_id": merge_id, "merge_commit": "c0ffee" if status == "merged" else None,
        "created_at": STAMP, "updated_at": STAMP})


def add_merge_session(scratch, merge_id, group_id, status) -> None:
    """A session with a claim and a file of its own."""
    insert_row(scratch, "git_merge_session", {
        "merge_id": merge_id, "group_id": group_id, "status": status, "created_at": STAMP, "project_id": "p_moved"})
    insert_row(scratch, "git_merge_session_claim", {"merge_id": merge_id, "claim_token": f"claim_{merge_id}"})
    insert_row(scratch, "git_merge_session_file", {"merge_id": merge_id, "path": "shared.txt", "resolved": 1})


@pytest.fixture
def source(tmp_path):
    """A SQLite database as a server leaves it, with rows and a version that no other database has."""
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        install(scratch)
        scratch.add_user("u_moved")
        scratch.add_project("p_moved")
        scratch.add_group("p_moved", "g_moved", "OPEN")
        for doc_id in ("d_first", "d_second"):
            scratch.add_document("p_moved", doc_id, "draft")
        add_agent(scratch, "agent_on", 1)
        add_agent(scratch, "agent_off", 0)
        scratch.execute("UPDATE alembic_version SET version_num = ?", [OF_THE_SOURCE])
        yield scratch


@pytest.fixture
def merges(source):
    """``source`` with a group in conflict, a merged one, one without a session, and a session without a group."""
    source.execute("PRAGMA foreign_keys = OFF")   # a group and its session refer to each other
    add_git_state(source, "g_conflict", "conflict", 11)
    add_git_state(source, "g_merged", "merged", 12)
    add_git_state(source, "g_plain", "none")
    add_merge_session(source, 11, "g_conflict", "open")
    add_merge_session(source, 12, "g_merged", "done")
    add_merge_session(source, 13, None, "aborted")
    assert source.foreign_key_violations() == []
    return source


@pytest.fixture
def empty(tmp_path):
    if testdb.db_kind() != "postgres":
        pytest.skip("needs --db=postgres")
    with migration_seed.open_scratch("postgres", tmp_path) as scratch:
        yield scratch


@pytest.fixture
def installed(empty):
    """A target that is in use: the rows of the baseline and a project of its own."""
    install(empty)
    empty.add_project("p_there")
    return empty


@pytest.fixture
def move(source):
    """``move(scratch, "--schema", "app")``: the tool from ``source`` to ``scratch``."""
    def run(scratch, *arguments):
        target = target_of(scratch)
        tool.main(["--target", target.kind, "--host", target.host, "--port", str(target.port), "--user", target.user,
                   "--password", target.password, "--database", target.database, "--sqlite-path", str(source.path),
                   *arguments])

    return run


def test_rows_arrive_in_an_empty_database_and_its_own_version_stays(source, empty, move):
    move(empty)

    tables = set(source.schema()["tables"]) - NOT_COPIED
    assert tables == set(empty.schema()["tables"]) - NOT_COPIED
    assert {table for table in tables if rows_of(source, table) != rows_of(empty, table)} == set()
    assert names_in(empty, "alembic_version", "version_num") == list(read_revisions().heads)
    assert empty.query("SELECT agent_id, enabled FROM agents ORDER BY agent_id") == [
        {"agent_id": "agent_off", "enabled": False}, {"agent_id": "agent_on", "enabled": True}]


def test_next_new_row_gets_the_number_after_the_moved_ones(empty, move):
    move(empty)
    last = empty.query("SELECT MAX(id) AS id FROM documents")[0]["id"]

    empty.add_document("p_moved", "d_new", "draft")

    assert empty.query("SELECT id FROM documents WHERE doc_id = ?", ["d_new"]) == [{"id": last + 1}]


def test_rows_of_the_target_are_replaced(source, installed, move):
    move(installed)

    assert rows_of(installed, "projects") == rows_of(source, "projects")


def test_row_without_its_parent_is_left_out_and_reported(source, empty, move, capsys):
    source.execute("PRAGMA foreign_keys = OFF")
    source.add_document("p_missing", "d_orphan", "draft")

    move(empty)

    assert names_in(empty, "documents", "doc_id") == ["d_first", "d_second"]
    assert "documents: 1 row(s)" in capsys.readouterr().out


def test_groups_and_the_merge_sessions_they_refer_to_arrive_complete(merges, empty, move, capsys):
    move(empty)

    assert tables_that_differ(merges, empty) == set()
    printed = capsys.readouterr().out
    assert "[OK]" in printed and "orphan" not in printed


def test_reference_to_a_missing_session_is_emptied_and_reported(merges, empty, move, capsys):
    add_git_state(merges, "g_lost", "merged", 99)

    move(empty)

    printed = capsys.readouterr().out
    assert "[OK]" in printed and "  group_git_state.merge_id: 1 value(s)\n" in printed
    merges.execute("UPDATE group_git_state SET merge_id = NULL WHERE group_id = 'g_lost'")
    assert tables_that_differ(merges, empty) == set()


def test_what_depends_on_a_row_without_its_parent_is_left_out_with_it(merges, empty, move, capsys):
    add_merge_session(merges, 14, "g_missing", "done")
    add_git_state(merges, "g_kept", "merged", 14)

    move(empty)

    printed = capsys.readouterr().out
    assert "[OK]" in printed and "  group_git_state.merge_id: 1 value(s)\n" in printed
    for table in ("git_merge_session", "git_merge_session_claim", "git_merge_session_file"):
        assert names_in(empty, table, "merge_id") == [11, 12, 13]
        assert f"  {table}: 1 row(s)" in printed
    assert empty.query("SELECT group_id FROM group_git_state WHERE merge_id IS NULL ORDER BY group_id") == [
        {"group_id": "g_kept"}, {"group_id": "g_plain"}]


def test_refused_row_that_has_its_parent_fails_with_everything_that_needs_it(merges, empty, move, capsys):
    merges.execute("UPDATE git_merge_session SET context = ? WHERE merge_id = 12", ["PostgreSQL stores no \0"])

    with pytest.raises(SystemExit) as stopped:
        move(empty)

    assert stopped.value.code == 1
    printed = capsys.readouterr().out
    assert "[FAIL]" in printed and "[OK]" not in printed and "orphan" not in printed
    for missing in ("git_merge_session: 1 row(s)", "git_merge_session_claim: 1 row(s)",
                    "git_merge_session_file: 1 row(s)", "group_git_state.merge_id: 1 value(s)"):
        assert f"  {missing} - " in printed
    assert "NUL" in printed


def test_rows_of_a_table_that_the_target_lacks_fail(source, empty, move, capsys):
    source.execute("CREATE TABLE only_here (id INTEGER PRIMARY KEY)")
    insert_row(source, "only_here", {"id": 1})

    with pytest.raises(SystemExit) as stopped:
        move(empty)

    assert stopped.value.code == 1
    printed = capsys.readouterr().out
    assert "  only_here: 1 row(s)" in printed and "[OK]" not in printed


def test_tables_that_need_each_other_stop_the_tool_before_it_connects(source, capsys):
    source.execute("CREATE TABLE ring_a (id INTEGER PRIMARY KEY, other INTEGER REFERENCES ring_b(id))")
    source.execute("CREATE TABLE ring_b (id INTEGER PRIMARY KEY, "
                   "other INTEGER NOT NULL REFERENCES ring_a(id) ON DELETE SET NULL)")
    source.execute("CREATE TABLE ring_child (id INTEGER PRIMARY KEY REFERENCES ring_a(id))")

    with pytest.raises(SystemExit) as stopped:
        tool.main(["--target", "postgres", "--host", "nowhere.invalid", "--port", "1", "--user", "u",
                   "--password", "p", "--database", "d", "--sqlite-path", str(source.path)])

    assert stopped.value.code == 1
    assert "each other: ring_a, ring_b\n" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [[], ["--no-migrate"]], ids=["prepared", "no-migrate"])
def test_other_schema_than_the_connected_one_leaves_the_rows_of_the_target(installed, move, capsys, arguments):
    before = {table: rows_of(installed, table) for table in installed.schema()["tables"]}

    with pytest.raises(SystemExit) as stopped:
        move(installed, "--schema", "app", *arguments)

    assert stopped.value.code == 78
    assert "--schema app, but the connection is in schema public" in capsys.readouterr().err
    assert {table: rows_of(installed, table) for table in installed.schema()["tables"]} == before


def test_account_in_another_schema_than_the_default_one_leaves_the_target_empty(empty, move):
    empty.execute("CREATE SCHEMA app")
    empty.execute(f'ALTER DATABASE "{empty.database}" SET search_path = app')

    with pytest.raises(SystemExit) as stopped:
        move(empty)

    assert stopped.value.code == 78
    assert empty.query("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname IN ('app', 'public')") == []


def test_database_of_another_program_is_left_alone(empty, move, capsys):
    empty.create_unrelated_table()

    with pytest.raises(SystemExit) as stopped:
        move(empty)

    assert stopped.value.code == 78
    assert "none of the known states" in capsys.readouterr().err
    assert set(empty.schema()["tables"]) == {"unrelated"}


def test_target_of_the_previous_method_gets_a_version_and_the_rows(source, empty, move):
    run_revisions(create_migration_engine(target_of(empty)), BASELINE)
    empty.add_project("p_there")
    empty.execute("DROP TABLE alembic_version")

    move(empty)

    assert names_in(empty, "alembic_version", "version_num") == list(read_revisions().heads)
    assert rows_of(empty, "projects") == rows_of(source, "projects")


def test_dry_run_counts_the_rows_without_a_connection(source, capsys):
    tool.main(["--target", "postgres", "--host", "nowhere.invalid", "--port", "1", "--user", "u", "--password", "p",
               "--database", "d", "--sqlite-path", str(source.path), "--dry-run"])

    lines = [line.split() for line in capsys.readouterr().out.splitlines() if line.startswith("  ")]
    counts = {words[0]: words[1] for words in lines if len(words) == 2}
    assert counts["documents"] == "2"
    assert set(counts) == set(source.schema()["tables"]) - NOT_COPIED


def test_tool_loads_neither_sqloader_nor_the_server_that_prepares_its_own_database(tmp_path):
    own = tmp_path / "own.db"
    settings = {"TESTING": "0", "DB_TYPE": "sqlite3", "DB_PATH": str(own), "FLOWGATE_STORAGE_DIR": str(tmp_path),
                "FLOWGATE_STARTUP_ENV_FILE": str(tmp_path / "startup.env")}

    finished = subprocess.run([sys.executable, "-c", LOADED], cwd=SERVER, env={**os.environ, **settings},
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    assert finished.stdout.split() == ["LOADED"], finished.stdout[-2000:] + finished.stderr[-2000:]
    assert not own.exists()
