"""Two processes that prepare the same database: one applies, the other waits and judges again."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from db_migration.errors import DatabaseUnavailable, LockTimeout
from db_migration.lock import lock_file_path, migration_lock
from db_migration.target import Target
from testkit import wait

SERVER = Path(__file__).resolve().parents[3]
PROCESS = """
import os, sys
from urllib.parse import unquote, urlsplit
from db_migration.lock import migration_lock
from db_migration.revisions import read_revisions
from db_migration.runner import apply_revisions
from db_migration.state import Step, judge_database
from db_migration.target import Target

kind, name, folder, after = sys.argv[1:]
if kind == "sqlite":
    target = Target(kind, path=name)
else:
    address = urlsplit(os.environ[{"postgres": "FLOWGATE_PG_TEST_DSN", "mysql": "FLOWGATE_MYSQL_TEST_DSN"}[kind]])
    target = Target(kind, host=address.hostname, port=address.port or 0, user=unquote(address.username or ""),
                    password=unquote(address.password or ""), database=name)
print("waiting", flush=True)
with migration_lock(target, 60):
    if after == "die":
        print("locked", flush=True)
        sys.stdin.readline()
        os._exit(9)
    found = judge_database(target, read_revisions(folder), baseline_rows={}, missing_files=lambda names: [],
                           differences=lambda names: [])
    applied = apply_revisions(found, folder).revisions if found.next_step(True) is Step.APPLY else ()
    print(found.state.name, *(done.revision for done in applied), flush=True)
"""


@pytest.fixture
def start(empty_database, folder):
    """``start()``: a process that prepares the scratch database; it is ended with the test."""
    running = []

    def process(after=""):
        name = str(empty_database.path) if empty_database.kind == "sqlite" else empty_database.database
        running.append(subprocess.Popen(
            [sys.executable, "-c", PROCESS, empty_database.kind, name, str(folder.path), after], cwd=SERVER,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"))
        assert running[-1].stdout.readline().strip() == "waiting", running[-1].stderr.read()
        return running[-1]

    yield process
    for started in running:
        started.kill()
        started.communicate()


def test_one_of_two_processes_applies_and_the_other_judges_again(empty_database, target, folder, start):
    folder.add_items()
    folder.add("second", "CREATE TABLE extra (id INTEGER)", after="items")
    with migration_lock(target, 10):
        processes = [start(), start()]
        wait.never(lambda: any(process.poll() is not None for process in processes), duration=1.0)
        assert "item" not in empty_database.schema()["tables"]

    answers = [process.communicate(timeout=60) for process in processes]

    assert [process.returncode for process in processes] == [0, 0], [error[-2000:] for _out, error in answers]
    assert sorted(out.strip() for out, _error in answers) == ["CURRENT", "EMPTY items second"]


def test_lock_ends_with_the_process_that_held_it(target, start):
    holder = start("die")
    assert holder.stdout.readline().strip() == "locked"
    with pytest.raises(LockTimeout):
        with migration_lock(target, 0.2):
            pass

    holder.communicate("now\n", timeout=30)

    assert holder.returncode == 9
    with migration_lock(target, 10):
        pass


def test_waiting_ends_with_an_error_that_is_worth_another_try(target):
    with migration_lock(target, 10):
        with pytest.raises(LockTimeout, match="still holds the migration lock") as failure:
            with migration_lock(target, 0.2):
                pass

    assert failure.value.exit_code == 1
    with migration_lock(target, 10):
        pass


def test_failure_inside_the_block_frees_the_lock(target):
    with pytest.raises(ValueError):
        with migration_lock(target, 10):
            raise ValueError
    with migration_lock(target, 10):
        pass


def test_lock_file_stays_and_is_shared_by_a_link_to_the_database(sqlite_scratch, sqlite_target, tmp_path):
    sqlite_scratch.execute("CREATE TABLE item (id INTEGER)")
    link = tmp_path / "link.db"
    try:
        link.symlink_to(sqlite_target.path)
    except OSError:
        pytest.skip("this system does not allow links")

    with migration_lock(Target("sqlite", path=str(link)), 10):
        with pytest.raises(LockTimeout):
            with migration_lock(sqlite_target, 0.2):
                pass

    assert os.path.exists(lock_file_path(sqlite_target))
    assert not os.path.exists(f"{link}.migrate-lock")


def test_missing_folder_cannot_be_locked(tmp_path):
    with pytest.raises(DatabaseUnavailable) as failure:
        with migration_lock(Target("sqlite", path=str(tmp_path / "gone" / "x.db")), 0.2):
            pass

    assert failure.value.exit_code == 1
