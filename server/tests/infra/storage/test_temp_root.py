"""flowgate.infra.storage.temp_root: the server's temp folders in the storage, and which of them a start removes."""
import logging
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from flowgate.flow.card.document_edit.rules import write_gate
from flowgate.infra.storage import temp_root
from testkit.fakes.temp_folders import failing_file_lock, no_default_temp  # noqa: F401 -- fixtures

SERVER = Path(__file__).resolve().parents[3]
# A server process of its own: it takes its owner lock, leaves one run folder and waits to be ended.
OWNER = ("import sys\n"
         "from flowgate.infra.storage import temp_root\n"
         "folder = temp_root.make_in(temp_root.run_root(), 'merge', 'left')\n"
         "(folder / 'left.txt').write_text('left')\n"
         "print(folder, flush=True)\n"
         "sys.stdin.readline()\n")

pytestmark = pytest.mark.usefixtures("store")


class Owner:
    def __init__(self):
        self.process = subprocess.Popen([sys.executable, "-c", OWNER], cwd=SERVER, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True)
        self.folder = Path(self.process.stdout.readline().strip())
        self.root = self.folder.parent
        self.lock = self.root.parent / f"{self.root.name}.lock"

    def kill(self):
        self.process.kill()
        self.process.communicate(timeout=30)


@pytest.fixture
def owners(storage_root):
    started = []

    def start():
        started.append(Owner())
        assert started[-1].folder.is_absolute() and (started[-1].folder / "left.txt").is_file()
        return started[-1]

    yield start
    for owner in started:
        if owner.process.returncode is None:
            owner.kill()


def lock_of(owner_folder):
    return owner_folder.parent / f"{owner_folder.name}.lock"


def test_a_temporary_folder_is_under_the_storage_and_goes_with_its_block(storage_root, no_default_temp):
    with temp_root.temporary("merge") as folder:
        (folder / "ours").write_text("x")
        owner = folder.parent
        assert owner.parent == storage_root / "runtime" / "server" and owner.name.startswith("own_")
        assert folder.name.startswith("merge-") and lock_of(owner).is_file()
        assert write_gate.internal_only(trees=[folder])  # removing it reads no document rows one by one

    assert not folder.exists() and list(owner.iterdir()) == [] and temp_root.run_root() == owner


def test_the_upload_folder_is_one_per_process_and_goes_at_a_normal_stop(storage_root):
    folder = temp_root.upload_folder()
    owner = folder.parent
    assert owner == temp_root.run_root() and folder.name.startswith("upload-")
    assert temp_root.upload_folder() == folder
    folder.rmdir()
    assert temp_root.upload_folder() == folder and folder.is_dir()

    temp_root.release()

    assert not owner.exists() and not lock_of(owner).exists()


def test_a_folder_that_cannot_be_made_fails_and_no_other_place_is_used(storage_root, no_default_temp):
    (storage_root / "runtime").write_text("a file in the way")

    with pytest.raises(OSError):
        with temp_root.temporary("merge"):
            pytest.fail("no folder can be made")


def test_the_folder_of_a_living_process_stays_and_goes_once_it_is_killed(owners):
    owner = owners()

    with temp_root.temporary("zip") as mine:
        assert temp_root.remove_left() == 0 and mine.is_dir()
    assert (owner.folder / "left.txt").is_file() and owner.lock.is_file()

    owner.kill()

    assert temp_root.remove_left() == 1
    assert not owner.root.exists() and not owner.lock.exists() and temp_root.run_root().is_dir()


def test_a_folder_without_its_lock_file_and_an_unknown_name_stay(owners):
    owner = owners()
    owner.kill()
    owner.lock.unlink()
    notes = temp_root.run_dir() / "notes"
    notes.mkdir()

    assert temp_root.remove_left() == 0
    assert (owner.folder / "left.txt").is_file() and notes.is_dir()


def test_an_owner_whose_lock_call_fails_stays(owners, failing_file_lock, caplog):
    owner = owners()
    owner.kill()
    failing_file_lock()
    caplog.set_level(logging.INFO)

    assert temp_root.remove_left() == 0
    assert (owner.folder / "left.txt").is_file() and owner.lock.is_file() and "cannot be taken" in caplog.text


def test_without_lock_support_folders_work_and_no_cleanup_removes_them(storage_root, failing_file_lock):
    failing_file_lock()

    with temp_root.temporary("probe") as folder:
        assert folder.is_dir()

    assert not lock_of(folder.parent).exists()
    assert temp_root.remove_left() == 0 and folder.parent.is_dir()


@pytest.mark.skipif(os.name == "nt", reason="symbolic links")
def test_the_target_of_a_link_stays_as_it_is(owners, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("keep")
    replaced, holding = owners(), owners()
    replaced.kill()
    holding.kill()
    shutil.rmtree(replaced.root)
    replaced.root.symlink_to(target, target_is_directory=True)
    (holding.folder / "link").symlink_to(target, target_is_directory=True)
    (temp_root.run_dir() / "link").symlink_to(target, target_is_directory=True)

    assert temp_root.remove_left() == 1
    assert [path.name for path in target.iterdir()] == ["keep.txt"]
    assert replaced.root.is_symlink() and replaced.lock.is_file() and not holding.root.exists()


def test_two_cleanups_at_once_remove_each_stopped_owner_once_without_an_error(owners, caplog):
    stopped = [owners(), owners()]
    for owner in stopped:
        owner.kill()

    with ThreadPoolExecutor(max_workers=2) as pool:
        removed = list(pool.map(lambda _: temp_root.remove_left(), range(2)))

    assert sum(removed) == 2 and not any(owner.root.exists() or owner.lock.exists() for owner in stopped)
    assert "cleanup failed" not in caplog.text


def test_a_normal_stop_removes_an_empty_owner_folder_and_keeps_a_used_one(storage_root):
    with temp_root.temporary("merge") as folder:
        owner = folder.parent
        temp_root.release()
        assert folder.is_dir() and lock_of(owner).is_file()

    temp_root.release()

    assert not owner.exists() and not lock_of(owner).exists()
