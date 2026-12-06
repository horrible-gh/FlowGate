"""``POST /remote/move`` and ``/remote/remove``: renames that never overwrite and deletions limited to files and tool debris."""
import pytest

from testkit.seed import ai_source as source_seed


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def move(remote, token, source_path, target_path):
    return remote(token, "move", {"source_path": source_path, "target_path": target_path})


def test_move_renames_a_file_with_its_bytes_and_permissions_and_makes_the_folders(remote, source, token):
    data = bytes(range(256)) + b"\r\n\x00\xff"
    script = source.put("bin.dat", data)
    script.chmod(0o755)

    status, body = move(remote, token, "bin.dat", "dest/deep/bin.dat")

    assert status == 200 and body["op"] == "move" and body["moved"] is True and body["size"] == len(data)
    assert (body["source_path"], body["target_path"]) == ("bin.dat", "dest/deep/bin.dat")
    assert not (source.root / "bin.dat").exists() and source.get("dest/deep/bin.dat") == data
    assert (source.root / "dest/deep/bin.dat").stat().st_mode & 0o777 == 0o755
    assert body["continuation"]["next_action"] == "write_report"


@pytest.mark.parametrize("target", ["docs/readme.md", "docs"], ids=["file", "folder"])
def test_move_never_overwrites_an_existing_target(remote, source, token, target):
    before = source.get("app/main.py")

    status, body = move(remote, token, "app/main.py", target)

    assert status == 409 and body["error"]["code"] == "conflict"
    assert target != "docs/readme.md" or body["error"]["details"]["reason"] == "target_exists"
    assert source.get("app/main.py") == before and "continuation" not in body


@pytest.mark.parametrize("from_path, to_path, status, reason", [
    ("missing.py", "new/deep/missing.py", 404, "source_not_found"),
    ("missing/parent.py", "new/deep/missing.py", 404, "source_not_found"),
    ("app", "new/deep/app", 422, None),
    ("app/main.py", "app/main.py", 422, "same_path"),
    ("app/main.py", "./app/main.py", 422, "same_path"),
    ("../outside.py", "new.py", 422, None),
    ("app/main.py", "../outside.py", 422, None),
    ("C:/outside.py", "new.py", 422, None),
    ("app/main.py", "/outside.py", 422, None),
    ("app/main.py", "new.py:stream", 422, None),
    ("app/main.py", ".git/config", 422, None),
    ("app/main.py", "NUL.txt", 422, None),
    ("app/main.py", "folder./file.py", 422, None),
])
def test_move_with_a_bad_path_is_refused_and_the_source_stays(remote, source, token, from_path, to_path, status, reason):
    before = source.get("app/main.py")

    answered, body = move(remote, token, from_path, to_path)

    assert answered == status
    if reason:
        assert body["error"]["details"]["reason"] == reason
    assert source.get("app/main.py") == before
    assert not (source.root / "new").exists() and not (source.root.parent / "outside.py").exists()


@pytest.mark.parametrize("fields", [
    {}, {"source_path": "app/main.py"}, {"source_path": "app/main.py", "target_path": ""},
    {"source_path": None, "target_path": "x"}, {"source_path": "app/main.py", "target_path": "x", "overwrite": True},
])
def test_move_with_a_bad_body_is_422(remote, token, fields):
    status, body = remote(token, "move", fields)

    assert status == 422 and body["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("through", ["source", "target", "leaf", "dangling"])
def test_move_does_not_follow_links(remote, source, token, tmp_path, through):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "main.py").write_bytes(b"outside")
    (source.root / "alias").symlink_to(outside if through != "dangling" else outside / "absent",
                                       target_is_directory=True)
    (source.root / "leaf").symlink_to(outside / "main.py")
    from_path, to_path = {"source": ("alias/main.py", "new/main.py"), "leaf": ("leaf", "new/main.py"),
                          "target": ("app/main.py", "alias/main.py"),
                          "dangling": ("app/main.py", "alias/main.py")}[through]

    status, _ = move(remote, token, from_path, to_path)

    assert status == 422
    assert (outside / "main.py").read_bytes() == b"outside" and (source.root / "app/main.py").exists()
    assert not (source.root / "new").exists()


@pytest.mark.parametrize("side", ["source", "target"])
def test_move_does_not_reach_into_a_nested_repository(remote, source, token, side):
    (source.root / "nested/.git").mkdir(parents=True)
    source.put("nested/inside.py", b"nested repo")
    from_path, to_path = (("nested/inside.py", "moved.py") if side == "source"
                          else ("app/main.py", "nested/new.py"))

    status, _ = move(remote, token, from_path, to_path)

    assert status == 422
    assert source.get("nested/inside.py") == b"nested repo" and (source.root / "app/main.py").exists()
    assert not (source.root / "moved.py").exists() and not (source.root / "nested/new.py").exists()


def test_remove_deletes_one_file(remote, source, token):
    status, body = remote(token, "remove", {"path": "docs/readme.md"})

    assert status == 200 and body["removed"] is True and body["path"] == "docs/readme.md"
    assert not (source.root / "docs/readme.md").exists() and (source.root / "app/main.py").exists()
    assert body["continuation"]["next_action"] == "write_report"


def test_remove_of_a_missing_path_or_a_folder_with_files_and_no_recursive_flag_is_404(remote, source, token):
    missing, _ = remote(token, "remove", {"path": "docs/absent.md"})
    folder, body = remote(token, "remove", {"path": "docs"})

    assert missing == 404 and folder == 404 and body["error"]["code"] == "not_found"
    assert (source.root / "docs/readme.md").exists()


def test_remove_of_an_empty_folder_needs_no_recursive_flag(remote, source, token):
    (source.root / "empty").mkdir()

    status, body = remote(token, "remove", {"path": "empty"})

    assert status == 200 and body["removed_file_count"] == 0 and not (source.root / "empty").exists()


def test_remove_deletes_a_whole_folder_of_tool_debris_when_asked_to(remote, source, token):
    source.put("node_modules/pkg/index.js", "x")
    source.put("node_modules/pkg/lib/util.js", "y")
    source.put("build/out.bin", "z")

    status, body = remote(token, "remove", {"path": "node_modules", "recursive": True})
    kept, _ = remote(token, "stat", {"path": "build"})

    assert status == 200 and body["recursive"] is True and body["removed_file_count"] == 2
    assert not (source.root / "node_modules").exists() and (source.root / "build/out.bin").exists()
    assert kept == 200


@pytest.mark.parametrize("path", ["docs", "app", ".git", "./.git", "docs/../.git"])
def test_remove_recursive_refuses_work_and_repository_data(remote, source, token, path):
    status, body = remote(token, "remove", {"path": path, "recursive": True})

    assert status == 422
    assert (source.root / "docs/readme.md").exists() and (source.root / ".git").is_dir()
    if path in ("docs", "app", ".git"):
        assert body["error"]["details"]["reason"] == "not_tool_artifact"


def test_remove_with_a_flag_that_is_not_a_boolean_is_422(remote, source, token):
    status, body = remote(token, "remove", {"path": "docs/readme.md", "recursive": "true"})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert (source.root / "docs/readme.md").exists()


def test_remove_of_a_folder_that_is_locked_is_409_and_keeps_it(remote, source, token, locked_folders, op_log):
    (source.root / "empty").mkdir()
    locked_folders.lock()

    status, body = remote(token, "remove", {"path": "empty"})

    assert status == 409 and body["error"]["code"] == "conflict" and body["error"]["details"]["reason"] == "path_locked"
    assert (source.root / "empty").is_dir() and op_log()[-1]["result"] == "conflict"


@pytest.mark.parametrize("operation, fields", [("remove", {}), ("write", {"content": "overwritten\n"})])
def test_a_card_document_body_file_is_refused_with_409_and_stays_untouched(remote, source, token, operation, fields):
    path = source.root / "docs/card-report.md"
    source_seed.card_report_with_file(source.flow, source.owner, path)
    source.put("docs/card-report.md", "# report\n")

    status, body = remote(token, operation, {"path": "docs/card-report.md", **fields})

    assert status == 409 and body["error"]["code"] == "card_document_edit_required"
    assert path.read_text() == "# report\n"
