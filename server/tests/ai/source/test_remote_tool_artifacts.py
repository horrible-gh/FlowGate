"""``remove`` of read-only files, of tool debris and of empty folders, and what it never deletes."""
import os
import stat

import pytest


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def make_readonly(path):
    os.chmod(path, stat.S_IREAD)


def test_remove_clears_the_read_only_bit_of_a_file_and_deletes_it(remote, source, token):
    locked = source.put("locked.txt", "x")
    make_readonly(locked)

    status, body = remote(token, "remove", {"path": "locked.txt"})

    assert status == 200 and body["removed"] is True and body["path"] == "locked.txt"
    assert not locked.exists()


def test_a_debris_folder_with_read_only_files_needs_the_recursive_flag_and_is_counted(remote, source, token):
    for name in ("node_modules/pkg/index.js", "node_modules/pkg/lib/util.js", "node_modules/pkg/lib/more.js"):
        make_readonly(source.put(name, "z"))

    plain, refusal = remote(token, "remove", {"path": "node_modules"})
    status, body = remote(token, "remove", {"path": "node_modules", "recursive": True})

    assert plain == 404 and refusal["error"]["code"] == "not_found"
    assert status == 200 and body["recursive"] is True and body["removed_file_count"] == 3
    assert not (source.root / "node_modules").exists()


@pytest.mark.parametrize("recursive", [False, True])
def test_an_empty_folder_goes_with_or_without_the_recursive_flag_and_its_parent_stays(remote, source, token, recursive):
    (source.root / "client/src/attachments").mkdir(parents=True)

    status, body = remote(token, "remove", {"path": "client/src/attachments", "recursive": recursive})

    assert status == 200 and body["removed"] is True and body["removed_file_count"] == 0
    assert body["recursive"] is recursive
    assert not (source.root / "client/src/attachments").exists() and (source.root / "client/src").is_dir()


@pytest.mark.parametrize("path", [".", ".git", ".git/objects"])
def test_the_source_root_and_the_repository_folder_are_never_removed_even_without_the_flag(remote, source, token, path):
    status, body = remote(token, "remove", {"path": path})

    assert status == 422 and body["error"]["details"]["reason"] == "not_tool_artifact"
    assert (source.root / ".git/HEAD").is_file() and (source.root / "app/main.py").is_file()


@pytest.mark.parametrize("path", [".", "./", "./app", "app/.", "app/./sub"])
def test_recursive_remove_reads_dot_segments_before_judging_the_path(remote, source, token, path):
    source.put("app/sub/inner.py", "x = 1\n")

    status, body = remote(token, "remove", {"path": path, "recursive": True})

    assert status == 422 and body["error"]["details"]["reason"] == "not_tool_artifact"
    assert (source.root / "app/main.py").is_file() and (source.root / "app/sub/inner.py").is_file()
    assert (source.root / ".git/HEAD").is_file()


@pytest.mark.parametrize("recursive", [False, True])
@pytest.mark.parametrize("path", ["alias", "alias/sub"])
def test_a_folder_alias_cannot_delete_the_folder_it_points_at(remote, source, token, path, recursive):
    source.put("realdir/sub/keep.txt", "keep")
    (source.root / "alias").symlink_to(source.root / "realdir", target_is_directory=True)

    status, body = remote(token, "remove", {"path": path, "recursive": recursive})

    assert status == 422 and body["error"]["details"]["reason"] == "not_tool_artifact"
    assert source.get("realdir/sub/keep.txt") == b"keep" and (source.root / "alias").is_symlink()


def test_an_alias_of_an_empty_folder_leaves_the_folder_in_place(remote, source, token):
    (source.root / "hollow").mkdir()
    (source.root / "alias").symlink_to(source.root / "hollow", target_is_directory=True)

    status, _ = remote(token, "remove", {"path": "alias"})

    assert status == 422 and (source.root / "hollow").is_dir()


@pytest.mark.parametrize("flag", ["false", "true", "yes", 1, 0])
def test_a_recursive_flag_that_is_not_a_boolean_never_recurses(remote, source, token, flag):
    source.put("node_modules/pkg/index.js", "x")

    status, body = remote(token, "remove", {"path": "node_modules", "recursive": flag})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert (source.root / "node_modules/pkg/index.js").is_file()


def test_a_removal_is_logged_with_its_path_and_a_refusal_with_its_result(remote, source, token, op_log):
    removed, _ = remote(token, "remove", {"path": "docs/readme.md"})
    refused, _ = remote(token, "remove", {"path": "app", "recursive": True})

    assert removed == 200 and refused == 422
    assert op_log() == [
        {"op": "remove", "result": "success", "error_code": None, "target_path": "docs/readme.md",
         "target_pattern": None, "bytes_processed": None},
        {"op": "remove", "result": "error", "error_code": "invalid_request", "target_path": "app",
         "target_pattern": None, "bytes_processed": None},
    ]


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("mode", [0o555, 0o200], ids=oct)
def test_a_debris_folder_whose_directories_deny_their_owner_is_deleted(remote, source, token, mode):
    source.put("node_modules/pkg/lib/util.js", "z")
    for name in ("node_modules/pkg/lib", "node_modules/pkg"):
        (source.root / name).chmod(mode)

    status, body = remote(token, "remove", {"path": "node_modules", "recursive": True})

    assert status == 200 and body["removed"] is True
    assert not (source.root / "node_modules").exists()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX directory permissions, which root ignores")
def test_a_file_that_its_read_only_folder_keeps_is_refused_and_keeps_its_mode(remote, source, token):
    kept = source.put("sealed/keep.txt", "x")
    kept.chmod(0o644)
    kept.parent.chmod(0o555)
    try:
        status, body = remote(token, "remove", {"path": "sealed/keep.txt"})

        assert status == 409 and body["error"]["details"]["reason"] == "path_locked"
        assert kept.stat().st_mode & 0o777 == 0o644
    finally:
        kept.parent.chmod(0o755)
