"""The copies made before a SQLite database is changed."""
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from db_migration import backup
from db_migration.backup import back_up, list_backups, prune_backups
from db_migration.errors import BackupError, RevisionFailed
from db_migration.runner import apply_revisions
from db_migration.state import State
from db_migration.target import Target
from testkit import wait

SERVER = Path(__file__).resolve().parents[3]
FAIL = "raise RuntimeError('stopped on purpose')"
MOMENT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
COPY = """
import sys
from datetime import datetime
from db_migration.backup import back_up
back_up(sys.argv[1], "goal", datetime.fromisoformat(sys.argv[2]))
"""


@pytest.fixture
def database(sqlite_scratch, sqlite_target, folder, judged):
    """The path of a database at the revision ``items``."""
    folder.add_items()
    apply_revisions(judged(sqlite_target, folder), folder.path)
    return sqlite_target.path


@pytest.fixture
def first_name(database):
    """The name a backup for ``goal`` made at ``MOMENT`` gets while it is free."""
    return Path(f"{database}.before-goal-20260102T030405000000Z.bak")


def damage(path) -> bytes:
    damaged = bytearray(Path(path).read_bytes())
    damaged[-4096:] = b"\xff" * 4096
    Path(path).write_bytes(damaged)
    return bytes(damaged)


def backup_files(database) -> set:
    """Finished or not."""
    return {path for path in Path(database).parent.iterdir() if ".bak" in path.name}


def test_first_backup_survives_every_failed_attempt(database, sqlite_target, folder, judged):
    assert list_backups(database) == []   # a new installation has nothing to back up
    folder.add("second", "UPDATE item SET name = 'second'", after="items")
    folder.add("third", "UPDATE item SET name = 'third'", after="second", then=FAIL)

    for _attempt in range(5):
        with pytest.raises(RevisionFailed):
            apply_revisions(judged(sqlite_target, folder), folder.path)

    failed = list_backups(database)
    assert [backup.goal for backup in failed] == ["third"] * 5
    versions = [judged(Target("sqlite", path=str(backup.path)), folder).version for backup in failed]
    assert versions == ["items", "second", "second", "second", "second"]

    folder.add("third", "UPDATE item SET name = 'third'", after="second")
    applied = apply_revisions(judged(sqlite_target, folder), folder.path)

    kept = list_backups(database)
    assert kept[:-1] == [failed[0], *failed[-2:]]
    assert kept[-1].path == applied.backup
    assert judged(Target("sqlite", path=str(kept[0].path)), folder).version == "items"


def test_existing_backup_is_not_overwritten(database, sqlite_scratch):
    first = back_up(database, "goal", MOMENT)
    content = first.read_bytes()
    sqlite_scratch.execute("UPDATE item SET name = 'later'")

    second = back_up(database, "goal", MOMENT)

    assert first.name.endswith(".before-goal-20260102T030405000000Z.bak")
    assert second != first and first.read_bytes() == content != second.read_bytes()
    assert [backup.path for backup in list_backups(database)] == [first, second]


def test_name_taken_during_the_copy_is_not_replaced(database, sqlite_scratch, first_name):
    sqlite_scratch.connection.execute("BEGIN EXCLUSIVE")   # the copy waits for the end of this
    with ThreadPoolExecutor(1) as pool:
        try:
            copying = pool.submit(back_up, database, "goal", MOMENT)
            wait.until(Path(f"{first_name}.partial").exists, timeout=20)
            first_name.write_text("made by another", encoding="utf-8")
        finally:
            sqlite_scratch.connection.rollback()
        saved = copying.result(timeout=60)

    assert first_name.read_text(encoding="utf-8") == "made by another"
    assert saved != first_name
    assert backup_files(database) == {first_name, saved}


def test_backups_made_at_the_same_moment_all_remain(database, folder, judged):
    with ThreadPoolExecutor(8) as pool:
        saved = list(pool.map(lambda _number: back_up(database, "goal", MOMENT), range(8)))

    assert len(set(saved)) == 8
    assert backup_files(database) == set(saved)
    assert {judged(Target("sqlite", path=str(path)), folder).version for path in saved} == {"items"}


def test_cleanup_leaves_a_journal_made_once_the_name_is_free(database, first_name, monkeypatch):
    partial = Path(f"{first_name}.partial")
    journal = Path(f"{partial}-journal")
    unlink = Path.unlink

    def taken_at_once(self, *args, **kwargs):
        unlink(self, *args, **kwargs)
        if self == partial:
            journal.write_text("made by another", encoding="utf-8")

    monkeypatch.setattr(backup, "_MOVES", False, raising=False)
    monkeypatch.setattr(Path, "unlink", taken_at_once)
    back_up(database, "goal", MOMENT)

    assert journal.read_text(encoding="utf-8") == "made by another"


def test_cleanup_leaves_the_files_under_a_name_given_away_by_a_rename(database, first_name, monkeypatch):
    partial = Path(f"{first_name}.partial")
    theirs = [partial, Path(f"{partial}-journal")]

    def renamed_and_taken(own, saved):
        os.rename(own, saved)
        for file in theirs:
            file.write_text("made by another", encoding="utf-8")

    monkeypatch.setattr(backup, "_MOVES", True, raising=False)
    monkeypatch.setattr(backup, "_publish", renamed_and_taken)
    back_up(database, "goal", MOMENT)

    assert [file.read_text(encoding="utf-8") for file in theirs] == ["made by another"] * 2


def test_unfinished_copy_of_another_call_is_left_alone(database, first_name):
    other = Path(f"{first_name}.partial")
    other.write_text("made by another", encoding="utf-8")

    saved = back_up(database, "goal", MOMENT)
    damage(database)
    with pytest.raises(BackupError):
        back_up(database, "goal", MOMENT)

    assert backup_files(database) == {other, saved}
    assert other.read_text(encoding="utf-8") == "made by another"


def test_copy_of_a_killed_process_never_counts_as_a_backup(database, sqlite_scratch, first_name):
    partial = Path(f"{first_name}.partial")
    sqlite_scratch.connection.execute("BEGIN EXCLUSIVE")   # the copy waits for the end of this
    process = subprocess.Popen([sys.executable, "-c", COPY, database, MOMENT.isoformat()], cwd=SERVER)
    try:
        wait.until(partial.exists, timeout=20)
    finally:
        process.kill()
        process.wait()
        sqlite_scratch.connection.rollback()
    assert list_backups(database) == []

    saved = back_up(database, "goal", MOMENT)

    assert [backup.path for backup in list_backups(database)] == [saved]
    assert prune_backups(database, "goal") == [partial]


def test_changes_still_in_the_write_ahead_log_are_copied(database, sqlite_scratch, contents):
    sqlite_scratch.query("PRAGMA journal_mode = WAL")
    sqlite_scratch.execute("UPDATE item SET name = 'in the log'")
    assert Path(f"{database}-wal").stat().st_size > 0

    saved = back_up(database, "goal")

    copy = type(sqlite_scratch)("sqlite", path=saved)
    try:
        assert contents(copy) == contents(sqlite_scratch)
    finally:
        copy.close()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file modes")
def test_backup_has_the_file_mode_of_the_database(database):
    os.chmod(database, 0o640)

    assert stat.S_IMODE(back_up(database, "goal").stat().st_mode) == 0o640


def test_damaged_database_is_neither_backed_up_nor_changed(database, sqlite_target, folder, judged):
    folder.add("second", "CREATE TABLE extra (id INTEGER)", after="items")
    behind = judged(sqlite_target, folder)
    damaged = damage(database)

    with pytest.raises(BackupError) as failure:
        apply_revisions(behind, folder.path)

    assert failure.value.exit_code == 78
    assert Path(database).read_bytes() == damaged
    assert backup_files(database) == set()


def test_cleaning_keeps_the_first_of_this_goal_and_the_recent_ones(database):
    old = [back_up(database, "earlier", MOMENT.replace(minute=minute)) for minute in (1, 2)]
    goal = [back_up(database, "goal", MOMENT.replace(minute=minute)) for minute in (3, 4, 5, 6, 7)]
    unfinished, other = Path(f"{goal[0]}.partial"), Path(f"{database}.before-goal.bak")
    unfinished.touch()
    other.touch()

    removed = prune_backups(database, "goal")

    assert set(removed) == {*old, goal[1], unfinished}
    assert [backup.path for backup in list_backups(database)] == [goal[0], *goal[2:]]
    assert other.exists()


def test_new_installation_and_current_database_get_no_backup(database, sqlite_target, folder, judged):
    assert judged(sqlite_target, folder).state is State.CURRENT
    assert list_backups(database) == []
