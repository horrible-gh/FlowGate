"""``POST /snapshots/cli/{id}/access``: read, stat, glob and search inside a Snapshot, and what stops them."""
import pytest

from flowgate.ai.source.repository import snapshot_usages
from testkit.seed import ai_source

FILES = {"notes/plan.txt": b"plan v1\nTODO later\n", "notes/more.txt": b"more\n", "top.md": b"# top\nTODO now\n"}


@pytest.fixture
def stale(run):
    """A stale Snapshot of FILES: its folder is complete and the worktree is not consulted."""
    return ai_source.publish_snapshot(run, FILES, stale=True)


def access(worker_client, row, **body):
    response = worker_client.post(f"/api/v1/snapshots/cli/{row['snapshot_id']}/access", json=body)
    return response.status_code, response.json()


def error(body):
    return body["detail"]["error"]


def test_read_of_an_active_snapshot_returns_the_file_and_records_the_use(api_client, live):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])

    status, body = access(worker_client, snapshot, operation="read", path="notes/plan.txt")

    assert status == 200 and body["ok"] is True and body["op"] == "read"
    assert body["content"] == "plan v1\n" and body["size"] == 8 and body["truncated"] is False
    assert body["snapshot"]["status"] == "active" and body["snapshot"]["current_worktree_validation_allowed"] is True
    usage = snapshot_usages.list_for_run(live.run["run_id"])
    assert [(row["snapshot_id"], row["operation"], row["stale_at_use"]) for row in usage] == [
        (snapshot["snapshot_id"], "read", False)]


def test_success_payload_never_names_the_scratch_folder_of_the_server(worker_client, stale):
    secret = str(ai_source.snapshot_dir(stale).parent)
    (ai_source.snapshot_dir(stale) / "source/top.md").write_text(f"root={secret}\nkept line\n", encoding="utf-8")

    status, body = access(worker_client, stale, operation="read", path="top.md")

    assert status == 200
    assert secret not in str(body) and "kept line" in body["content"]


@pytest.mark.parametrize("request_body, field, expected", [
    ({"operation": "stat", "path": "notes"}, "kind", "directory"),
    ({"operation": "stat", "path": "notes/more.txt"}, "kind", "file"),
    ({"operation": "glob", "pattern": "notes/*.txt"}, "paths", ["notes/more.txt", "notes/plan.txt"]),
    ({"operation": "status"}, "op", "status"),
])
def test_stat_glob_and_status_report_on_an_active_snapshot(api_client, live, request_body, field, expected):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])
    status, body = access(worker_client, snapshot, **request_body)

    assert status == 200 and body[field] == expected and body["snapshot"]["status"] == "active"


def test_search_finds_matching_lines_below_a_directory_and_honours_the_glob_and_limit(worker_client, stale):
    everywhere = access(worker_client, stale, operation="search", pattern="todo", ignore_case=True)[1]
    filtered = access(worker_client, stale, operation="search", pattern="TODO", glob="*.md")[1]
    limited = access(worker_client, stale, operation="search", pattern="TODO", max_results=1)[1]
    below = access(worker_client, stale, operation="search", pattern="more", path="notes")[1]

    assert sorted((hit["file"], hit["line"]) for hit in everywhere["matches"]) == [
        ("notes/plan.txt", 2), ("top.md", 2)]
    assert [hit["file"] for hit in filtered["matches"]] == ["top.md"] and filtered["total"] == 1
    assert limited["total"] == 1 and limited["truncated"] is True
    assert below["matches"] == [{"file": "notes/more.txt", "line": 1, "text": "more"}]


def test_read_window_returns_part_of_a_file_and_says_it_is_cut(worker_client, stale):
    status, body = access(worker_client, stale, operation="read", path="notes/plan.txt", offset=2, length=4)

    assert status == 200
    assert (body["content"], body["offset"], body["returned_bytes"], body["truncated"]) == ("an v", 2, 4, True)


def test_access_of_a_stale_snapshot_is_readable_and_always_warns(worker_client, run, stale):
    status, body = access(worker_client, stale, operation="read", path="top.md")

    assert status == 200 and body["content"] == "# top\nTODO now\n"
    snapshot = body["snapshot"]
    assert snapshot["status"] == "stale" and snapshot["warning"] == "ACTIVE SNAPSHOT IS STALE"
    assert snapshot["current_worktree_validation_allowed"] is False
    assert "stale snapshot" in snapshot["validation_claim"]
    assert [row["stale_at_use"] for row in snapshot_usages.list_for_run(run["run_id"])] == [True]


@pytest.mark.parametrize("state, status, code", [
    ("deleted", 410, "snapshot_deleted"),
    ("failed", 409, "snapshot_failed"),
    ("requested", 409, "snapshot_not_ready"),
    ("approved", 409, "snapshot_not_ready"),
    ("rejected", 409, "snapshot_not_ready"),
])
def test_a_snapshot_that_is_not_readable_is_refused_with_its_state(worker_client, run, state, status, code):
    row = ai_source.create_snapshot(run, status=state, reason="not needed")

    answered, body = access(worker_client, row, operation="read", path="top.md")

    assert answered == status and error(body)["code"] == code
    assert body["detail"]["state"] == state and body["detail"]["snapshot_id"] == row["snapshot_id"]
    if state == "failed":
        assert error(body)["details"]["failure_code"] == "snapshot_create_failed"
    if state == "rejected":
        assert error(body)["details"]["rejection_reason"] == "not needed"
    assert snapshot_usages.list_for_run(run["run_id"]) == []


def test_a_failed_snapshot_hides_the_server_paths_of_its_stored_reason(worker_client, run):
    scratch = ai_source.snapshot_dir(ai_source.create_snapshot(run, status="created")).parent
    reason = f"OSError: cannot copy {scratch}/snap_x/source from /opt/secret/work/tree"
    row = ai_source.create_snapshot(run, status="failed", failure=("snapshot_create_failed", reason))

    _, body = access(worker_client, row, operation="status")

    message = error(body)["message"]
    assert "OSError" in message and str(scratch) not in message and "/opt/secret" not in message


def test_a_created_snapshot_whose_folder_is_missing_is_a_failed_access(worker_client, run):
    row = ai_source.create_snapshot(run, status="created")

    status, body = access(worker_client, row, operation="read", path="top.md")

    assert status == 409 and error(body)["code"] == "snapshot_failed"
    assert error(body)["details"]["reason"] == "snapshot_missing" and body["detail"]["state"] == "failed"


@pytest.mark.parametrize("operation", ["write", "run", "", None], ids=["write", "run", "empty", "null"])
def test_an_unsupported_operation_is_422(worker_client, stale, operation):
    status, body = access(worker_client, stale, operation=operation)

    assert status == 422 and error(body)["code"] == "snapshot_operation_invalid"


@pytest.mark.parametrize("operation", ["read", "stat"])
@pytest.mark.parametrize("path", [
    "../top.md", "/etc/passwd", "notes/../top.md", "notes/./plan.txt", "C:/top.md", "C:\\top.md",
    "\\\\host\\share\\x", "//host/x", "notes//plan.txt", "", ".", "a\x01b",
])
def test_a_path_outside_the_snapshot_is_refused_as_invalid(worker_client, stale, operation, path):
    status, body = access(worker_client, stale, operation=operation, path=path)

    assert status == 422 and error(body)["code"] == "snapshot_path_invalid"


def test_glob_pattern_that_leaves_the_snapshot_is_refused(worker_client, stale):
    status, body = access(worker_client, stale, operation="glob", pattern="../*")

    assert status == 422 and error(body)["code"] == "snapshot_path_invalid"


def test_a_missing_path_is_404_and_a_directory_is_not_a_file(worker_client, stale):
    missing_status, missing = access(worker_client, stale, operation="read", path="notes/absent.txt")
    folder_status, folder = access(worker_client, stale, operation="read", path="notes")

    assert missing_status == 404 and error(missing)["code"] == "snapshot_path_not_found"
    assert folder_status == 422 and error(folder)["code"] == "snapshot_path_not_file"


@pytest.mark.parametrize("fields, code", [
    ({}, "snapshot_pattern_required"),
    ({"pattern": ""}, "snapshot_pattern_required"),
    ({"pattern": "("}, "snapshot_pattern_invalid"),
    ({"pattern": "TODO", "path": "top.md"}, "snapshot_path_not_directory"),
    ({"pattern": "TODO", "path": "../"}, "snapshot_path_invalid"),
])
def test_a_bad_search_is_422_with_its_own_code(worker_client, stale, fields, code):
    status, body = access(worker_client, stale, operation="search", **fields)

    assert status == 422 and error(body)["code"] == code


def test_a_link_inside_the_snapshot_is_refused_and_never_searched(worker_client, run, tmp_path):
    row = ai_source.publish_snapshot(run, {"a.txt": b"a\n"})
    outside = tmp_path / "outside.txt"
    outside.write_text("TODO outside\n", encoding="utf-8")
    source = ai_source.snapshot_dir(row) / "source"
    (source / "link.txt").symlink_to(outside)
    (source / "linkdir").symlink_to(tmp_path, target_is_directory=True)

    read_status, read = access(worker_client, row, operation="read", path="link.txt")
    through_status, through = access(worker_client, row, operation="read", path="linkdir/outside.txt")
    _, searched = access(worker_client, row, operation="search", pattern="TODO")
    _, globbed = access(worker_client, row, operation="glob", pattern="*")

    assert read_status == 403 and error(read)["code"] == "snapshot_path_escape"
    assert through_status == 403 and error(through)["code"] == "snapshot_path_escape"
    assert searched["matches"] == []
    assert globbed["paths"] == ["a.txt"]


def test_the_access_route_returns_the_file_of_a_stale_snapshot_with_its_state(worker_client, stale):
    response = worker_client.post(f"/api/v1/snapshots/cli/{stale['snapshot_id']}/access",
                                  json={"operation": "read", "path": "notes/more.txt"})

    assert response.status_code == 200
    assert response.json()["content"] == "more\n" and response.json()["snapshot"]["status"] == "stale"


@pytest.mark.parametrize("offset, status, code, kind", [
    (-1, 409, "snapshot_io_failed", "OSError"),
    ("abc", 500, "snapshot_operation_failed", "ValueError"),
])
def test_an_error_nobody_authored_while_reading_is_named_and_records_no_use(
        worker_client, run, stale, offset, status, code, kind):
    answered, body = access(worker_client, stale, operation="read", path="top.md", offset=offset)

    assert answered == status and error(body)["code"] == code
    assert kind in error(body)["message"] and str(ai_source.snapshot_dir(stale)) not in error(body)["message"]
    assert body["detail"]["snapshot_id"] == stale["snapshot_id"]
    assert snapshot_usages.list_for_run(run["run_id"]) == []
