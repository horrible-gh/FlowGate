import os

import pytest

from flowgate.infra.db import connection
from flowgate.infra.storage import files
from testkit import seed


@pytest.fixture
def work(tmp_path):
    """A folder of this test only: the store keeps its database and storage next to tmp_path."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def test_new_file_is_written_with_its_directories(store, work):
    path = work / "a" / "b" / "doc.md"
    files.write_new_file(path, b"hello")
    assert path.read_bytes() == b"hello"
    assert sorted(item.name for item in path.parent.iterdir()) == ["doc.md"]


def test_new_file_is_removed_when_the_transaction_rolls_back(store, work):
    path = work / "doc.md"
    with pytest.raises(RuntimeError):
        with store.transaction():
            files.write_new_file(path, b"hello")
            assert path.exists()
            raise RuntimeError("abort")
    assert not path.exists()


def test_new_file_stays_when_the_transaction_commits(store, work):
    path = work / "doc.md"
    with store.transaction():
        files.write_new_file(path, b"hello")
    assert path.read_bytes() == b"hello"


def test_unreferenced_old_file_is_kept_aside_as_an_orphan(store, work):
    path = work / "doc.md"
    path.write_bytes(b"old")
    files.write_new_file(path, b"new")
    assert path.read_bytes() == b"new"
    orphans = [item for item in work.iterdir() if ".orphan-" in item.name]
    assert len(orphans) == 1 and orphans[0].read_bytes() == b"old"


def test_file_of_a_document_is_not_overwritten(store, storage_root):
    owner = seed.users.create_admin()
    flow = seed.flows.create_flow(seed.projects.create_project(owner))
    stored = "documents/p/main/0001-N_doc.md"
    path = storage_root / stored
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    seed.documents.create_document(flow, owner, file_path=stored)
    with pytest.raises(files.StorageUnwritable):
        files.write_new_file(path, b"new")
    assert path.read_bytes() == b"old"
    assert sorted(item.name for item in path.parent.iterdir()) == [path.name]


def test_overwrite_replaces_the_bytes_exactly(store, work):
    path = work / "doc.md"
    path.write_bytes(b"old")
    files.overwrite_file(path, b"line\r\nnext\n")
    assert path.read_bytes() == b"line\r\nnext\n"
    assert sorted(item.name for item in work.iterdir()) == ["doc.md"]


def test_identity_tells_the_file_apart_from_a_replacement(store, work):
    path = work / "doc.md"
    path.write_bytes(b"one")
    identity = files.file_identity(path)
    assert files.is_same_file_as(path, identity) is True
    path.unlink()
    path.write_bytes(b"two-longer")
    assert files.is_same_file_as(path, identity) is False


def test_identity_of_missing_or_directory_is_none(work):
    assert files.file_identity(work / "none") is None
    assert files.file_identity(work) is None
    assert files.is_same_file_as(work / "none", None) is False


def test_owned_file_is_removed_only_while_it_is_the_same(store, work):
    path = work / "doc.md"
    path.write_bytes(b"one")
    identity = files.file_identity(path)
    path.unlink()
    path.write_bytes(b"another file")
    assert files.remove_owned_file(path, identity) is False
    assert path.exists()
    assert files.remove_owned_file(path, files.file_identity(path)) is True
    assert not path.exists()


def test_same_file_compares_identity_and_falls_back_to_the_path(work):
    path = work / "a.txt"
    path.write_text("x")
    assert files.same_file(path, work / "." / "a.txt") is True
    assert files.same_file(work / "a.txt", work / "b.txt") is False
    assert files.same_file(work / "x" / "..", work) is True


def test_replace_restorably_can_be_restored(store, work):
    path = work / "doc.md"
    path.write_bytes(b"original")
    replaced = files.replace_restorably(path, b"changed", files.file_identity(path))
    assert path.read_bytes() == b"changed"
    assert replaced.keep.read_bytes() == b"original"
    assert replaced.restore() is True
    assert path.read_bytes() == b"original"
    assert replaced.restore() is True


def test_replace_restorably_release_drops_the_kept_original(store, work):
    path = work / "doc.md"
    path.write_bytes(b"original")
    replaced = files.replace_restorably(path, b"changed", files.file_identity(path))
    replaced.release()
    assert not replaced.keep.exists()
    assert path.read_bytes() == b"changed"


def test_replace_restorably_refuses_when_the_file_changed(store, work):
    path = work / "doc.md"
    path.write_bytes(b"original")
    identity = files.file_identity(path)
    path.unlink()
    path.write_bytes(b"someone else")
    with pytest.raises(files.FileChanged):
        files.replace_restorably(path, b"changed", identity)
    assert path.read_bytes() == b"someone else"
    assert sorted(item.name for item in work.iterdir()) == ["doc.md"]


def test_replace_restorably_without_identity_is_refused(store, work):
    path = work / "doc.md"
    path.write_bytes(b"original")
    with pytest.raises(files.FileChanged):
        files.replace_restorably(path, b"changed", None)


def test_restore_is_refused_after_the_path_changed_again(store, work):
    path = work / "doc.md"
    path.write_bytes(b"original")
    replaced = files.replace_restorably(path, b"changed", files.file_identity(path))
    path.unlink()
    path.write_bytes(b"third writer")
    assert replaced.restore() is False
    assert path.read_bytes() == b"third writer"
    assert replaced.keep.read_bytes() == b"original"


def test_tracked_new_file_follows_the_transaction_outcome(store, work):
    kept, dropped = work / "kept.txt", work / "dropped.txt"
    kept.write_text("x")
    dropped.write_text("x")
    assert connection.track_new_file(kept) is False
    with pytest.raises(RuntimeError):
        with store.transaction():
            assert connection.track_new_file(dropped) is True
            raise RuntimeError("abort")
    assert kept.exists() and not dropped.exists()


def test_tracked_file_that_is_no_longer_ours_stays(store, work):
    path = work / "other.txt"
    path.write_text("x")
    with pytest.raises(RuntimeError):
        with store.transaction():
            connection.track_new_file(path, still_ours=lambda _path: False)
            raise RuntimeError("abort")
    assert path.exists()
