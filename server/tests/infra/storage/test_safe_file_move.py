import sys

import pytest

from flowgate.infra.storage import safe_file_move
from flowgate.infra.storage.safe_path import MutationPathUnsafeError

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="atomic no-replace move: Linux")


@pytest.fixture
def work(tmp_path):
    """A folder of this test only: the store keeps its database and storage next to tmp_path."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


@pytest.mark.parametrize("value, expected", [
    ("a/b.txt", "a/b.txt"),
    ("a//b/./c.txt", "a/b/c.txt"),
    ("a\\b.txt", "a/b.txt"),
    ("new/dir/file.txt", "new/dir/file.txt"),
])
def test_move_path_is_normalised(work, value, expected):
    assert safe_file_move.canonical_move_path(work, value) == expected


@pytest.mark.parametrize("value", [
    ".git/config", "a/.git/x", "a/.GIT", "con", "a/NUL.txt", "a/aux", "lpt1", "a/b:c", "a/b*c", "a/b?c", "a/b<c",
    "a/trailing.", "a/trailing ", "a/", "../x", "/abs", "",
])
def test_unsafe_move_path_is_refused(work, value):
    with pytest.raises(MutationPathUnsafeError):
        safe_file_move.canonical_move_path(work, value)


@linux_only
def test_file_is_moved_and_the_size_is_returned(store, work):
    (work / "a.txt").write_bytes(b"hello")
    assert safe_file_move.move_file(work, "a.txt", "sub/dir/b.txt") == 5
    assert not (work / "a.txt").exists()
    assert (work / "sub" / "dir" / "b.txt").read_bytes() == b"hello"


@linux_only
def test_move_keeps_the_file_mode(store, work):
    source = work / "run.sh"
    source.write_text("x")
    source.chmod(0o755)
    safe_file_move.move_file(work, "run.sh", "bin/run.sh")
    assert (work / "bin" / "run.sh").stat().st_mode & 0o777 == 0o755


@linux_only
def test_existing_destination_is_never_replaced(store, work):
    (work / "a.txt").write_text("source")
    (work / "b.txt").write_text("target")
    with pytest.raises(OSError):
        safe_file_move.move_file(work, "a.txt", "b.txt")
    assert (work / "a.txt").read_text() == "source"
    assert (work / "b.txt").read_text() == "target"


@linux_only
def test_missing_source_is_refused(store, work):
    with pytest.raises(FileNotFoundError):
        safe_file_move.move_file(work, "none.txt", "b.txt")


@linux_only
def test_directory_source_is_refused(store, work):
    (work / "folder").mkdir()
    with pytest.raises(MutationPathUnsafeError):
        safe_file_move.move_file(work, "folder", "other")


@linux_only
def test_move_into_a_nested_repository_is_refused(store, work):
    (work / "a.txt").write_text("source")
    (work / "other" / ".git").mkdir(parents=True)
    with pytest.raises(MutationPathUnsafeError):
        safe_file_move.move_file(work, "a.txt", "other/a.txt")
    assert (work / "a.txt").exists()
