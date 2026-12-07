"""``GET /snapshots/cli/{id}/status`` and ``POST /snapshots/cli/{id}/access``: who may ask and what a worker sees."""
import pytest

from testkit import seed
from testkit.seed import ai_source

ACCESS = {"operation": "status"}


def status_of(worker_client, row):
    response = worker_client.get(f"/api/v1/snapshots/cli/{row['snapshot_id']}/status")
    return response.status_code, response.json()


def error_of(body):
    return body["detail"]["error"]["code"]


@pytest.mark.parametrize("state", ["requested", "approved", "rejected", "failed", "deleted"])
def test_status_reports_a_stored_state_and_never_allows_current_worktree_claims(worker_client, run, state):
    row = ai_source.create_snapshot(run, status=state, reason="not needed")

    response = worker_client.get(f"/api/v1/snapshots/cli/{row['snapshot_id']}/status")
    body = response.json()

    assert response.status_code == 200 and body["ok"] is True
    assert body["snapshot"]["status"] == state and body["snapshot"]["snapshot_id"] == row["snapshot_id"]
    assert body["snapshot"]["run_id"] == run["run_id"] and body["snapshot"]["stale"] is False
    assert body["snapshot"]["current_worktree_validation_allowed"] is False


def test_status_of_a_rejected_request_carries_the_reason_and_of_a_failed_one_its_failure(worker_client, run):
    rejected = ai_source.create_snapshot(run, status="rejected", reason="out of scope")
    failed = ai_source.create_snapshot(run, status="failed", failure=("snapshot_create_failed", "copy failed"))

    _, rejected_body = status_of(worker_client, rejected)
    _, failed_body = status_of(worker_client, failed)

    assert rejected_body["snapshot"]["rejection_reason"] == "out of scope"
    assert failed_body["snapshot"]["failure_code"] == "snapshot_create_failed"
    assert failed_body["snapshot"]["failure_reason"] == "copy failed"


def test_status_of_a_failed_snapshot_hides_server_paths_in_its_reason(api_client, run, worker_client):
    scratch = ai_source.snapshot_dir(ai_source.create_snapshot(run, status="created")).parent
    reason = f"PermissionError: cannot write {scratch}/snap_x/source and /opt/secret/app/x.py: boom"
    failed = ai_source.create_snapshot(run, status="failed", failure=("snapshot_create_failed", reason))

    _, body = status_of(worker_client, failed)

    text = body["snapshot"]["failure_reason"]
    assert "PermissionError" in text and "boom" in text
    assert str(scratch) not in text and "/opt/secret" not in text


def test_status_of_an_active_snapshot_allows_current_worktree_claims_and_leaks_no_locator(api_client, live):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])

    status, body = status_of(worker_client, snapshot)

    assert status == 200
    meta = body["snapshot"]
    assert (meta["status"], meta["available"], meta["current_worktree_validation_allowed"]) == ("active", True, True)
    assert meta["scope"] == "selected_files" and meta["requested_paths"] == sorted(["notes/more.txt", "notes/plan.txt"])
    assert str(live.slot.path) not in str(body) and "snapshot_path" not in meta


def test_status_rechecks_the_content_and_reports_a_disguised_edit_as_stale(api_client, live):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])
    ai_source.edit_keeping_mtime(live.slot.path / "notes/plan.txt", b"plan v2\n")

    status, body = status_of(worker_client, snapshot)

    assert status == 200
    meta = body["snapshot"]
    assert (meta["status"], meta["stale"], meta["current_worktree_validation_allowed"]) == ("stale", True, False)
    assert meta["warning"] == "ACTIVE SNAPSHOT IS STALE"


def test_status_keeps_a_snapshot_active_when_only_the_modification_time_changed(api_client, live):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])
    (live.slot.path / "notes/plan.txt").touch()

    _, body = status_of(worker_client, snapshot)

    assert body["snapshot"]["status"] == "active" and body["snapshot"]["stale"] is False


def test_status_of_a_created_snapshot_without_its_folder_cannot_be_validated(worker_client, run):
    row = ai_source.create_snapshot(run, status="created")

    status, body = status_of(worker_client, row)

    assert status == 200
    assert body["snapshot"]["available"] is False and body["snapshot"]["integrity_error"] == "snapshot_missing"
    assert body["snapshot"]["current_worktree_validation_allowed"] is False


def test_status_closes_a_snapshot_whose_source_was_swapped_for_a_link(worker_client, run, tmp_path):
    row = ai_source.publish_snapshot(run, {"a.txt": b"a\n"})
    final = ai_source.snapshot_dir(row)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (final / "source" / "a.txt").unlink()
    (final / "source").rmdir()
    (final / "source").symlink_to(elsewhere, target_is_directory=True)

    status, body = status_of(worker_client, row)

    assert status == 200
    assert (body["snapshot"]["status"], body["snapshot"]["available"]) == ("stale", False)
    assert body["snapshot"]["integrity_error"] == "snapshot_integrity_error"


@pytest.mark.parametrize("route", ["status", "access"])
def test_a_caller_without_a_live_token_is_401(api_client, run, route):
    row = ai_source.create_snapshot(run, status="created")
    call = {"status": lambda c: c.get(f"/api/v1/snapshots/cli/{row['snapshot_id']}/status"),
            "access": lambda c: c.post(f"/api/v1/snapshots/cli/{row['snapshot_id']}/access", json=ACCESS)}[route]

    anonymous = call(api_client())
    forged = call(api_client(token="not-a-token"))

    assert anonymous.status_code == 401 and forged.status_code == 401


@pytest.mark.parametrize("route", ["status", "access"])
def test_an_unknown_snapshot_is_404_and_one_of_another_project_is_403(api_client, admin_user, worker_client, run, route):
    other = seed.projects.create_project(admin_user, name="otherproj")
    foreign_run = ai_source.create_cli_run(seed.flows.create_flow(other), admin_user)
    foreign = ai_source.create_snapshot(foreign_run, status="created")
    call = {"status": lambda row: worker_client.get(f"/api/v1/snapshots/cli/{row}/status"),
            "access": lambda row: worker_client.post(f"/api/v1/snapshots/cli/{row}/access", json=ACCESS)}[route]

    unknown = call("snap_missing")
    other_project = call(foreign["snapshot_id"])

    assert unknown.status_code == 404 and unknown.json() == {"detail": "Resource not found"}
    assert other_project.status_code == 403 and other_project.json() == {"detail": "Worker project mismatch"}


@pytest.mark.parametrize("route", ["status", "access"])
def test_a_snapshot_of_another_run_or_flow_is_403_snapshot_forbidden(admin_user, worker_client, project, flow, route):
    same_flow = ai_source.create_cli_run(flow, admin_user)
    other_flow = ai_source.create_cli_run(seed.flows.create_flow(project), admin_user)
    call = {"status": lambda row: worker_client.get(f"/api/v1/snapshots/cli/{row}/status"),
            "access": lambda row: worker_client.post(f"/api/v1/snapshots/cli/{row}/access", json=ACCESS)}[route]

    for foreign_run in (same_flow, other_flow):
        row = ai_source.create_snapshot(foreign_run, status="created")
        response = call(row["snapshot_id"])

        assert response.status_code == 403
        assert error_of(response.json()) == "snapshot_forbidden"
        assert response.json()["detail"]["state"] == "forbidden"


def call_with(client, route, row):
    if route == "status":
        return client.get(f"/api/v1/snapshots/cli/{row['snapshot_id']}/status")
    return client.post(f"/api/v1/snapshots/cli/{row['snapshot_id']}/access", json=ACCESS)


@pytest.mark.parametrize("route", ["status", "access"])
@pytest.mark.parametrize("kind", ["no_run", "superseded", "unknown_run"])
def test_a_token_that_is_not_a_live_run_token_is_403_request_forbidden(api_client, admin_user, run, route, kind):
    row = ai_source.create_snapshot(run, status="created")
    token = {
        "no_run": lambda: seed.tokens.issue_worker_token(run["document"], admin_user),
        "superseded": lambda: seed.tokens.issue_worker_token(run["document"], admin_user, ai_run_id=run["run_id"]),
        "unknown_run": lambda: seed.tokens.issue_worker_token(run["document"], admin_user, ai_run_id="run-never-existed"),
    }[kind]()

    response = call_with(api_client(token=token["raw_token"]), route, row)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "snapshot_request_forbidden"


@pytest.mark.parametrize("route", ["status", "access"])
@pytest.mark.parametrize("action_scope, doc_type, code", [
    ("workflow_decide", "N", "snapshot_request_capability_required"),
    ("test_run", "TR", "snapshot_source_read_required"),
])
def test_a_run_without_the_source_read_capability_is_403(api_client, admin_user, flow, route, action_scope, doc_type, code):
    run = ai_source.create_cli_run(flow, admin_user, doc_type=doc_type, action_scope=action_scope)
    row = ai_source.create_snapshot(run, status="created")

    response = call_with(api_client(token=run["raw_token"]), route, row)

    assert response.status_code == 403 and response.json()["detail"]["code"] == code


def test_a_read_only_review_run_may_read_its_snapshot(api_client, admin_user, flow):
    run = ai_source.create_cli_run(flow, admin_user, doc_type="N", action_scope="review")
    row = ai_source.create_snapshot(run, status="requested")

    status, body = status_of(api_client(token=run["raw_token"]), row)

    assert status == 200 and body["snapshot"]["status"] == "requested"
