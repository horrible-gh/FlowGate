"""Server paths never reach a worker: stored failure and rejection texts, read results and cleanup errors."""
import pytest

from flowgate.ai.source.repository import snapshot_requests as snapshots
from testkit import seed
from testkit.seed import ai_source

SCRATCH_MARK = "<flowgate-snapshot-scratch>"
WORKTREE_MARK = "<flowgate-worktree>"
FILES = {"a.txt": b"a\n", "notes/more.txt": b"more\n"}
BASE = "/api/v1/snapshots"


def status_of(worker_client, row):
    response = worker_client.get(f"{BASE}/cli/{row['snapshot_id']}/status")
    assert response.status_code == 200
    return response.json()["snapshot"]


def refusal_of(worker_client, row):
    """The error object a worker gets when it asks the access route about a Snapshot it may not read."""
    response = worker_client.post(f"{BASE}/cli/{row['snapshot_id']}/access", json={"operation": "status"})
    assert response.status_code == 409
    return response.json()["detail"]["error"]


def scratch_of(run) -> str:
    """The token scratch folder of the run's worker token (where its Snapshot folders live)."""
    probe = ai_source.create_snapshot(run, status="created")
    return str(ai_source.snapshot_dir(probe).parent.parent)


@pytest.mark.parametrize("stored, shown", [
    (r"denied: 'D:\\elsewhere\\secret.txt'", "denied: '<redacted-path>'"),
    ("denied: 'D:/elsewhere/secret.txt'", "denied: '<redacted-path>'"),
    (r"at \\fileserver\share\flowgate\x.py", "at <redacted-path>"),
    ("open /srv/unknown-host/work/tok/x failed", "open <redacted-path> failed"),
    ("requested path does not exist: dir/sub/b.txt", "requested path does not exist: dir/sub/b.txt"),
    ("see http://127.0.0.1:8089/flowgate/api/v1/help", "see http://127.0.0.1:8089/flowgate/api/v1/help"),
    ("snapshot-to-worktree/main promotion is prohibited", "snapshot-to-worktree/main promotion is prohibited"),
])
def test_a_stored_failure_reason_loses_unknown_absolute_paths_but_keeps_relative_text(worker_client, run, stored, shown):
    row = ai_source.create_snapshot(run, status="failed", failure=("snapshot_create_failed", stored))

    assert status_of(worker_client, row)["failure_reason"] == shown
    assert refusal_of(worker_client, row)["message"] == shown


@pytest.mark.parametrize("spelling", ["native", "backslashes", "doubled backslashes"])
def test_a_stored_failure_reason_loses_the_scratch_path_in_every_spelling(worker_client, run, spelling):
    scratch = scratch_of(run)
    spelled, sep = {"native": (scratch, "/"), "backslashes": (scratch.replace("/", "\\"), "\\"),
                    "doubled backslashes": (scratch.replace("/", "\\\\"), "\\\\")}[spelling]
    leaked = sep.join([spelled, "source-snapshots", "snap_x", "source", "a.py"])
    row = ai_source.create_snapshot(run, status="failed", failure=("snapshot_create_failed", f"OSError: cannot write '{leaked}'"))

    for shown in (status_of(worker_client, row)["failure_reason"], refusal_of(worker_client, row)["message"]):
        assert shown.startswith(f"OSError: cannot write '{SCRATCH_MARK}")
        assert spelled not in shown and "a.py" in shown


def test_a_stored_failure_reason_names_the_worktree_only_by_its_marker(api_client, live):
    worker_client = api_client(token=live.run["raw_token"])
    leaked = live.slot.path / "notes/plan.txt"
    row = ai_source.create_snapshot(live.run, status="failed",
                                    failure=("snapshot_create_failed", f"[Errno 13] Permission denied: '{leaked}'"))

    assert status_of(worker_client, row)["failure_reason"] == (
        f"[Errno 13] Permission denied: '{WORKTREE_MARK}/notes/plan.txt'")
    assert str(live.slot.path) not in refusal_of(worker_client, row)["message"]


@pytest.mark.parametrize("typed, kept", [
    ("use a relative path please, not {scratch}/x or /srv/unknown-host/app/y", ["use a relative path please, not", "or"]),
    ("C:\\storage\\flowgate\\work\\secret\\tok_x \uc0c1\ub300\uacbd\ub85c", ["\uc0c1\ub300\uacbd\ub85c"]),
])
def test_a_rejection_reason_loses_server_paths_and_keeps_the_text_the_human_typed(worker_client, run, typed, kept):
    scratch = scratch_of(run)
    reason = typed.replace("{scratch}", scratch)
    row = ai_source.create_snapshot(run, status="rejected", reason=reason)

    assert snapshots.get(row["snapshot_id"])["rejection_reason"] == reason
    status_text = status_of(worker_client, row)["rejection_reason"]
    access_text = refusal_of(worker_client, row)["details"]["rejection_reason"]

    for shown in (status_text, access_text):
        assert all(text in shown for text in kept)
        assert not any(leak in shown for leak in (scratch, "/srv/unknown-host", "C:\\storage"))


@pytest.mark.parametrize("route", ["status", "access"])
def test_the_rejection_reason_never_reaches_a_run_of_another_flow(api_client, admin_user, run, project, route):
    row = ai_source.create_snapshot(run, status="rejected", reason="reviewer-only note")
    stranger = ai_source.create_cli_run(seed.flows.create_flow(project), admin_user)
    caller = api_client(token=stranger["raw_token"])

    if route == "status":
        response = caller.get(f"{BASE}/cli/{row['snapshot_id']}/status")
    else:
        response = caller.post(f"{BASE}/cli/{row['snapshot_id']}/access", json={"operation": "status"})

    assert response.status_code == 403 and "reviewer-only note" not in response.text


def test_a_read_and_a_search_name_the_worktree_only_by_its_marker_and_keep_other_text(api_client, live):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])
    copy = ai_source.snapshot_dir(snapshot) / "source/notes/more.txt"
    copy.write_text(f"root={live.slot.path}\nelsewhere=/srv/unknown-host/app/y\n", encoding="utf-8")
    url = f"{BASE}/cli/{snapshot['snapshot_id']}/access"

    read = worker_client.post(url, json={"operation": "read", "path": "notes/more.txt"})
    found = worker_client.post(url, json={"operation": "search", "pattern": "root="})

    assert read.status_code == 200 and found.status_code == 200
    assert read.json()["content"] == f"root={WORKTREE_MARK}\nelsewhere=/srv/unknown-host/app/y\n"
    assert found.json()["matches"] == [{"file": "notes/more.txt", "line": 1, "text": f"root={WORKTREE_MARK}"}]
    assert str(live.slot.path) not in read.text + found.text


@pytest.mark.parametrize("state, field", [("created", "cleanup_last_error"), ("failed", "cleanup_warning")])
def test_a_failed_delete_reports_its_error_without_the_server_path(client, run, project, tree_removal, state, field):
    if state == "created":
        row = ai_source.publish_snapshot(run, FILES)
    else:
        row = ai_source.create_snapshot(run, status="failed")
        ai_source.place_files(snapshots.get(row["snapshot_id"]), FILES)
    scratch = str(ai_source.snapshot_dir(row).parent.parent)
    tree_removal.fails()

    response = client.post(f"{BASE}/{row['snapshot_id']}/cleanup")

    assert response.status_code == 200
    text = response.json()["request"][field]
    assert "PermissionError" in text and "access denied" in text and SCRATCH_MARK in text
    assert scratch not in text
    if state == "created":
        assert scratch not in snapshots.get(row["snapshot_id"])["cleanup_last_error"]
        [event] = ai_source.events(project["project_id"], "snapshot_delete_failed")
        assert scratch not in event["metadata"]["failure_reason"]
