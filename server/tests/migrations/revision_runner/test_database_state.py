"""Which state a database is in: every state from a made-up catalog, and what real databases are read as."""
import os
from dataclasses import replace
from pathlib import Path

import pytest

from db_migration.errors import RevisionFolderError
from db_migration.revisions import Revisions, read_revisions
from db_migration.state import Catalog, State, Step, judge, judge_database
from db_migration.target import Target

CODE = Revisions(("r3",), frozenset({"r1", "r2", "r3"}))
BASELINE = {"alembic_version": 1, "migrations": 2, "users": 0, "roles": 3, "v_users": 0}
FILES = {"001.sql", "002.sql"}
SQLITE, POSTGRES, MARIADB = Target("sqlite", path="x.db"), Target("postgres"), Target("mysql")


def tables(*names, **other) -> dict:
    return {**{name: "table" for name in names}, **other}


def judged(target, catalog, code=CODE, *, different=(), allowed_newer=""):
    return judge(target, catalog, code, baseline_rows=BASELINE, missing_files=lambda names: sorted(FILES - set(names)),
                 differences=lambda names: different, allowed_newer=allowed_newer)


VERSIONED = tables("alembic_version", "users")
LEDGER = tables("migrations", "users")
APPLY, STOP, START = Step.APPLY, Step.STOP, Step.START
# state, target, catalog, step with automatic migration, step without it
CASES = {
    "two versions": (State.SEVERAL_VERSIONS, POSTGRES, Catalog(VERSIONED, ("r1", "r2")), STOP, STOP),
    "newest version": (State.CURRENT, MARIADB, Catalog(VERSIONED, ("r3",)), START, START),
    "earlier version": (State.BEHIND, MARIADB, Catalog(VERSIONED, ("r1",)), APPLY, STOP),
    "unknown version": (State.NEWER, SQLITE, Catalog(VERSIONED, ("r4",)), STOP, STOP),
    "nothing": (State.EMPTY, MARIADB, Catalog(), APPLY, STOP),
    "version table without rows": (State.EMPTY, MARIADB, Catalog(tables("alembic_version"), ()), APPLY, STOP),
    "ledger without rows": (State.EMPTY, POSTGRES, Catalog(tables("migrations"), None, frozenset()), APPLY, STOP),
    "both without rows": (State.EMPTY, SQLITE, Catalog(tables("alembic_version", "migrations"), (), frozenset()),
                          APPLY, STOP),
    "MariaDB stopped between tables": (
        State.INTERRUPTED_INSTALL, MARIADB, Catalog(VERSIONED, (), None, {"users": 0}), STOP, STOP),
    "MariaDB stopped at the empty ledger": (
        State.INTERRUPTED_INSTALL, MARIADB,
        Catalog(tables("alembic_version", "migrations"), (), frozenset(), {"migrations": 0}), STOP, STOP),
    "MariaDB stopped before the version": (
        State.INTERRUPTED_INSTALL, MARIADB,
        Catalog(tables("alembic_version", "migrations", "roles", v_users="view"), (), frozenset(FILES),
                {"migrations": 2, "roles": 3}), STOP, STOP),
    "MariaDB with a user": (State.UNKNOWN, MARIADB, Catalog(VERSIONED, (), None, {"users": 1}), STOP, STOP),
    "MariaDB with more rows than the baseline": (
        State.UNKNOWN, MARIADB, Catalog(tables("alembic_version", "roles"), (), None, {"roles": 4}), STOP, STOP),
    "MariaDB with a foreign table": (
        State.UNKNOWN, MARIADB, Catalog(tables("alembic_version", "users", "shop"), (), None, {"users": 0}),
        STOP, STOP),
    "MariaDB of the previous method": (State.OLD_MARIADB, MARIADB, Catalog(LEDGER, None, frozenset(FILES)), STOP, STOP),
    "MariaDB with an empty ledger": (
        State.OLD_MARIADB, MARIADB, Catalog(tables("migrations"), None, frozenset()), STOP, STOP),
    "every file": (State.OLD_COMPLETE, POSTGRES, Catalog(LEDGER, None, frozenset(FILES)), Step.HAND_OVER, STOP),
    "every file and a version table without rows": (
        State.OLD_COMPLETE, SQLITE, Catalog({**LEDGER, **VERSIONED}, (), frozenset(FILES)), Step.HAND_OVER, STOP),
    "one file missing": (State.OLD_INCOMPLETE, SQLITE, Catalog(LEDGER, None, frozenset({"001.sql"})), STOP, STOP),
    "ledger without rows beside tables": (State.UNKNOWN, SQLITE, Catalog(LEDGER, None, frozenset()), STOP, STOP),
    "foreign table": (State.UNKNOWN, SQLITE, Catalog(tables("shop")), STOP, STOP),
    "only a view": (State.UNKNOWN, POSTGRES, Catalog(tables(v="view")), STOP, STOP),
    "only a sequence": (State.UNKNOWN, POSTGRES, Catalog(tables(s="sequence")), STOP, STOP),
    "view instead of the version table": (
        State.UNKNOWN, POSTGRES, Catalog(tables(alembic_version="view"), ("r3",)), STOP, STOP),
    "view without rows instead of the version table": (
        State.UNKNOWN, MARIADB, Catalog(tables(alembic_version="view"), ()), STOP, STOP),
    "sequence instead of the version table": (
        State.UNKNOWN, MARIADB, Catalog(tables("migrations", alembic_version="sequence"), None, frozenset(FILES)),
        STOP, STOP),
    "foreign table instead of the version table": (
        State.UNKNOWN, POSTGRES, Catalog(tables(alembic_version="foreign table"), ("r3",)), STOP, STOP),
    "every file but a view instead of the version table": (
        State.UNKNOWN, SQLITE, Catalog({**LEDGER, "alembic_version": "view"}, None, frozenset(FILES)), STOP, STOP),
    "view instead of the ledger": (
        State.UNKNOWN, SQLITE, Catalog(tables("users", migrations="view"), None, frozenset(FILES)), STOP, STOP),
    "view without rows instead of the ledger": (
        State.UNKNOWN, POSTGRES, Catalog(tables(migrations="view"), None, frozenset()), STOP, STOP),
    "MariaDB with a view instead of the ledger": (
        State.UNKNOWN, MARIADB, Catalog(tables(migrations="view")), STOP, STOP),
    "MariaDB stopped with a view instead of the ledger": (
        State.UNKNOWN, MARIADB, Catalog(tables("alembic_version", migrations="view"), ()), STOP, STOP),
    "newest version beside a view with the name of the ledger": (
        State.CURRENT, POSTGRES, Catalog(tables("alembic_version", migrations="view"), ("r3",)), START, START),
}


@pytest.mark.parametrize("case", CASES)
def test_state_and_next_step(case):
    state, target, catalog, automatic, manual = CASES[case]

    found = judged(target, catalog)

    assert found.state is state
    assert (found.next_step(True), found.next_step(False)) == (automatic, manual)


def test_structure_is_compared_only_when_no_file_is_missing():
    complete, incomplete = (Catalog(LEDGER, None, frozenset(names)) for names in (FILES, {"001.sql"}))

    different = judged(SQLITE, complete, different=["users.email"])

    assert (different.state, different.differences) == (State.OLD_MISMATCH, ("users.email",))
    assert different.next_step(True) is Step.STOP
    assert judged(SQLITE, incomplete, different=["users.email"]).missing == ("002.sql",)


def test_newer_version_starts_only_when_the_settings_name_it():
    catalog = Catalog(VERSIONED, ("r4",))

    named, other = (judged(SQLITE, catalog, allowed_newer=name) for name in ("r4", "r5"))

    assert (named.state, named.next_step(True), named.next_step(False)) == (State.NEWER, START, START)
    assert other.next_step(True) is STOP


def test_two_heads_stop_whatever_the_database_holds(folder):
    folder.add("first")
    folder.add("left", after="first")
    folder.add("right", after="first")
    code = read_revisions(folder.path)

    assert code == Revisions(("left", "right"), frozenset({"first", "left", "right"}))
    for catalog in (Catalog(), Catalog(VERSIONED, ("left",))):
        found = judged(SQLITE, catalog, code)
        assert (found.state, found.next_step(True)) == (State.SEVERAL_HEADS, STOP)


def test_only_an_unfinished_installation_is_told_to_create_the_database_again():
    details = {name: judged(target, catalog).detail for name, (_state, target, catalog, *_steps) in CASES.items()}

    assert {name for name, text in details.items() if "create the database again" in text} == {
        "MariaDB stopped between tables", "MariaDB stopped at the empty ledger", "MariaDB stopped before the version"}
    assert {name for name, text in details.items() if "can still use it" in text} == {
        "MariaDB of the previous method", "MariaDB with an empty ledger"}


def test_folder_without_a_usable_revision_is_an_error(folder):
    with pytest.raises(RevisionFolderError, match="no revision"):
        read_revisions(folder.path)
    folder.add("first", after="gone")
    with pytest.raises(RevisionFolderError):
        read_revisions(folder.path)


# ── real databases ───────────────────────────────────────────────────────────

def read_state(target):
    return judge_database(target, CODE, baseline_rows=BASELINE,
                          missing_files=lambda names: sorted(FILES - set(names)), differences=lambda names: [])


REAL = {
    "nothing": (State.EMPTY, lambda scratch: None),
    "ledger without rows": (State.EMPTY, lambda scratch: scratch.create_ledger([])),
    "every file": (State.OLD_COMPLETE, lambda scratch: scratch.create_ledger(sorted(FILES))),
    "one file missing": (State.OLD_INCOMPLETE, lambda scratch: scratch.create_ledger(["001.sql"])),
    "foreign table": (State.UNKNOWN, lambda scratch: scratch.create_unrelated_table()),
    "only a view": (State.UNKNOWN, lambda scratch: scratch.execute("CREATE VIEW v AS SELECT 1 AS x")),
    "newest version": (State.CURRENT, lambda scratch: scratch.execute(
        "CREATE TABLE alembic_version AS SELECT 'r3' AS version_num")),
    "two versions": (State.SEVERAL_VERSIONS, lambda scratch: scratch.execute(
        "CREATE TABLE alembic_version AS SELECT 'r1' AS version_num UNION SELECT 'r2'")),
    "ledger of another form": (State.UNREADABLE, lambda scratch: scratch.execute(
        "CREATE TABLE migrations (id INTEGER)")),
    "ledger with a row without a name": (State.UNREADABLE, lambda scratch: scratch.execute(
        "CREATE TABLE migrations AS SELECT '001.sql' AS filename UNION ALL SELECT NULL")),
    "version table of another form": (State.UNREADABLE, lambda scratch: scratch.execute(
        "CREATE TABLE alembic_version (id INTEGER)")),
    "version table with a row without a version": (State.UNREADABLE, lambda scratch: scratch.execute(
        "CREATE TABLE alembic_version AS SELECT 'r3' AS version_num UNION ALL SELECT NULL")),
    "view instead of the version table": (State.UNKNOWN, lambda scratch: scratch.execute(
        "CREATE VIEW alembic_version AS SELECT 'r3' AS version_num")),
    "view instead of the ledger": (State.UNKNOWN, lambda scratch: scratch.execute(
        "CREATE VIEW migrations AS SELECT '001.sql' AS filename UNION SELECT '002.sql'")),
}


@pytest.mark.parametrize("case", REAL)
def test_real_database_is_read_without_a_change(empty_database, target, contents, case):
    if empty_database.kind == "mysql":
        pytest.skip("the states of MariaDB differ")
    state, prepare = REAL[case]
    prepare(empty_database)
    before = contents(empty_database)

    found = read_state(target)

    assert found.state is state, found.detail
    assert found.exit_code == 78
    assert contents(empty_database) == before


@pytest.mark.parametrize("name", ["s", "alembic_version", "migrations"])
def test_sequence_alone_makes_a_postgres_database_unknown(empty_database, target, name):
    if empty_database.kind != "postgres":
        pytest.skip("needs --db=postgres")
    empty_database.execute(f"CREATE SEQUENCE {name}")

    assert read_state(target).state is State.UNKNOWN


def test_other_schema_than_the_configured_one_is_unreadable(empty_database, target):
    if empty_database.kind != "postgres":
        pytest.skip("needs --db=postgres")

    found = read_state(replace(target, schema="app"))

    assert (found.state, found.exit_code) == (State.UNREADABLE, 78)
    assert "DB_SCHEMA=app" in found.detail
    assert read_state(target).target.schema == "public"


def test_missing_sqlite_file_is_empty_and_is_not_created(tmp_path):
    path = tmp_path / "new.db"

    assert read_state(Target("sqlite", path=str(path))).state is State.EMPTY
    assert list(tmp_path.iterdir()) == []


def test_link_to_a_missing_sqlite_file_is_empty(tmp_path):
    link = tmp_path / "link.db"
    try:
        link.symlink_to(tmp_path / "new.db")
    except OSError:
        pytest.skip("this system does not allow links")

    assert read_state(Target("sqlite", path=str(link))).state is State.EMPTY


@pytest.mark.parametrize("folder_is", ["a file", "missing", "closed"])
def test_sqlite_path_that_cannot_be_looked_up_is_unreadable(tmp_path, folder_is):
    folder = tmp_path / "folder"
    if folder_is == "a file":
        folder.write_text("", encoding="utf-8")
    elif folder_is == "closed":
        folder.mkdir()
        (folder / "x.db").touch()
        folder.chmod(0)
        if os.access(folder, os.X_OK):
            folder.chmod(0o700)
            pytest.skip("this account may enter every folder")
    try:
        found = read_state(Target("sqlite", path=str(folder / "x.db")))
    finally:
        if folder_is == "closed":
            folder.chmod(0o700)

    assert (found.state, found.exit_code) == (State.UNREADABLE, 1)
    assert found.next_step(True) is STOP


def test_unusable_sqlite_files_are_unreadable(tmp_path):
    text = tmp_path / "text.db"
    text.write_text("this is not a database\n" * 100, encoding="utf-8")

    wrong, closed = (read_state(Target("sqlite", path=str(path))) for path in (text, tmp_path))

    assert (wrong.state, wrong.exit_code) == (State.UNREADABLE, 78)
    assert (closed.state, closed.exit_code) == (State.UNREADABLE, 1)
    assert Path(text).read_text(encoding="utf-8").startswith("this is not")


def test_server_that_does_not_answer_is_worth_another_try():
    # Port 1 on this machine: nothing listens there.
    target = Target("postgres", host="127.0.0.1", port=1, user="someone", password="kept-secret", database="none")

    found = read_state(target)

    assert (found.state, found.exit_code) == (State.UNREADABLE, 1)
    assert "kept-secret" not in found.detail
