import os

import pytest

from flowgate.infra.storage import filesystem


@pytest.fixture
def work(tmp_path):
    """A folder of this test only: the store keeps its database and storage next to tmp_path."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def test_rename_moves_a_file_and_creates_the_parent(store, work):
    source = work / "a.txt"
    source.write_text("one")
    destination = work / "deep" / "dir" / "b.txt"
    filesystem.safe_rename(source, destination)
    assert not source.exists()
    assert destination.read_text() == "one"


def test_rename_replaces_an_existing_destination(store, work):
    source, destination = work / "a.txt", work / "b.txt"
    source.write_text("new")
    destination.write_text("old")
    filesystem.safe_rename(source, destination)
    assert destination.read_text() == "new"
    assert sorted(path.name for path in work.iterdir()) == ["b.txt"]


def test_rename_moves_a_directory(store, work):
    (work / "src").mkdir()
    (work / "src" / "f.txt").write_text("x")
    filesystem.safe_rename(work / "src", work / "dst")
    assert (work / "dst" / "f.txt").read_text() == "x"


def test_rename_of_a_missing_source_is_refused(store, work):
    with pytest.raises(FileNotFoundError):
        filesystem.safe_rename(work / "none.txt", work / "b.txt")


def test_subtree_is_merged_into_an_existing_folder(store, work):
    source, destination = work / "src", work / "dst"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "x.txt").write_text("from-src")
    (source / "top.txt").write_text("top")
    (destination / "sub").mkdir(parents=True)
    (destination / "sub" / "y.txt").write_text("keep")
    filesystem.move_subtree(source, destination)
    assert (destination / "sub" / "x.txt").read_text() == "from-src"
    assert (destination / "sub" / "y.txt").read_text() == "keep"
    assert (destination / "top.txt").read_text() == "top"
    assert not source.exists()


def test_subtree_overwrites_a_file_of_the_same_name(store, work):
    (work / "src").mkdir()
    (work / "dst").mkdir()
    (work / "src" / "f.txt").write_text("new")
    (work / "dst" / "f.txt").write_text("old")
    filesystem.move_subtree(work / "src", work / "dst")
    assert (work / "dst" / "f.txt").read_text() == "new"


def test_subtree_of_a_missing_source_is_refused(store, work):
    with pytest.raises(FileNotFoundError):
        filesystem.move_subtree(work / "none", work / "dst")


def test_ensure_dir_is_idempotent(work):
    filesystem.ensure_dir(work / "a" / "b")
    filesystem.ensure_dir(work / "a" / "b")
    assert (work / "a" / "b").is_dir()


def test_managed_tree_is_removed_with_its_content(store, work):
    target = work / "scratch" / "run1"
    (target / "nested").mkdir(parents=True)
    (target / "nested" / "f.txt").write_text("x")
    filesystem.remove_managed_tree(target, work)
    assert not target.exists()
    assert work.is_dir()


def test_managed_tree_refuses_the_root_itself(store, work):
    with pytest.raises(filesystem.TreeDeleteRefused) as refused:
        filesystem.remove_managed_tree(work, work)
    assert refused.value.code == "outside_allowed_root"
    assert work.is_dir()


def test_managed_tree_refuses_a_target_outside_the_root(store, work):
    root, outside = work / "root", work / "outside"
    root.mkdir()
    outside.mkdir()
    with pytest.raises(filesystem.TreeDeleteRefused) as refused:
        filesystem.remove_managed_tree(outside, root)
    assert refused.value.code == "outside_allowed_root"
    assert outside.is_dir()


def test_managed_tree_missing_target_is_an_error_unless_allowed(store, work):
    with pytest.raises(FileNotFoundError):
        filesystem.remove_managed_tree(work / "gone", work)
    filesystem.remove_managed_tree(work / "gone", work, missing_ok=True)


def test_managed_tree_refuses_a_file_target(store, work):
    (work / "f.txt").write_text("x")
    with pytest.raises(filesystem.TreeDeleteRefused) as refused:
        filesystem.remove_managed_tree(work / "f.txt", work)
    assert refused.value.code == "unsafe_target"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_managed_tree_refuses_a_linked_target_and_keeps_what_it_points_at(store, work):
    real = work / "elsewhere"
    real.mkdir()
    (real / "keep.txt").write_text("x")
    root = work / "root"
    root.mkdir()
    (root / "link").symlink_to(real, target_is_directory=True)
    with pytest.raises(filesystem.TreeDeleteRefused) as refused:
        filesystem.remove_managed_tree(root / "link", root)
    assert refused.value.code == "unsafe_target"
    assert (real / "keep.txt").read_text() == "x"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_managed_tree_refuses_a_linked_parent_directory(store, work):
    real = work / "real"
    (real / "inner").mkdir(parents=True)
    root = work / "root"
    root.mkdir()
    (root / "alias").symlink_to(real, target_is_directory=True)
    with pytest.raises(filesystem.TreeDeleteRefused) as refused:
        filesystem.remove_managed_tree(root / "alias" / "inner", root)
    assert refused.value.code == "unsafe_parent"
    assert (real / "inner").is_dir()


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
def test_managed_tree_with_read_only_directories_is_removed_and_a_linked_one_is_left_alone(store, work):
    outside = work / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    target = work / "scratch" / "run1"
    module = target / "home" / "go" / "pkg" / "mod" / "text@v1"
    (module / "cases").mkdir(parents=True)
    (module / "go.mod").write_text("x")
    (module / "cases" / "cases.go").write_text("x")
    (module / "link").symlink_to(outside, target_is_directory=True)
    for folder in (module / "cases", module, module.parent, outside):
        folder.chmod(0o555)
    filesystem.remove_managed_tree(target, work)
    assert not target.exists()
    assert (outside / "keep.txt").read_text() == "x"
    assert outside.stat().st_mode & 0o777 == 0o555
    outside.chmod(0o755)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX directory permissions, which root ignores")
def test_managed_tree_does_not_open_the_read_only_directory_it_stands_in(store, work):
    parent = work / "scratch"
    (parent / "run1").mkdir(parents=True)
    parent.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            filesystem.remove_managed_tree(parent / "run1", work)
        assert parent.stat().st_mode & 0o777 == 0o555
        assert (parent / "run1").is_dir()
    finally:
        parent.chmod(0o755)


def test_path_presence_is_answered_by_lstat(work):
    (work / "f.txt").write_text("x")
    assert filesystem.path_present(work / "f.txt") is True
    assert filesystem.path_present(work / "none.txt") is False


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_dangling_link_counts_as_present(work):
    (work / "dangling").symlink_to(work / "missing")
    assert filesystem.path_present(work / "dangling") is True


def test_project_key_is_stable_and_distinct():
    first = filesystem.project_key("p1")
    assert first == filesystem.project_key("p1")
    assert first != filesystem.project_key("p2")
    assert "/" not in first


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("mode", [0o000, 0o200, 0o400, 0o600], ids=oct)
def test_managed_tree_with_directories_their_owner_cannot_open_is_removed(store, work, mode):
    target = work / "scratch" / "run1"
    closed = target / "home" / "mod"
    (closed / "cases").mkdir(parents=True)
    (closed / "cases" / "cases.go").write_text("x")
    for folder in (closed / "cases", closed, target):
        folder.chmod(mode)
    filesystem.remove_managed_tree(target, work)
    assert not os.path.lexists(target)
