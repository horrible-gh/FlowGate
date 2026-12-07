"""Retired Snapshot routes (request, approve, reject, materialize, run) and the closing of the old requests.

Every retired route sits behind the access boundary, so what a caller gets depends on who it is: no valid
login is 401, a user without a role in the Snapshot's project is 403 and an unknown Snapshot is 404 before the
route itself is reached. Only a caller that passes the boundary meets the 410.
"""
import pytest

from flowgate.ai.source.repository import snapshot_requests as snapshots
from flowgate.ai.source.snapshot import access as snapshot_access
from flowgate.ai.source.snapshot import materialization
from flowgate.ai.source.snapshot import request as snapshot_request
from flowgate.ai.source.tools import api_server
from testkit import seed
from testkit.seed import ai_source

RETIRED = "snapshot_feature_retired"
SYSTEM = "u-system"
BASE = "/api/v1/snapshots"
# Routes that carry a Snapshot id (the boundary looks the Snapshot up first) and routes that do not.
SESSION_WITH_ID = [f"{BASE}/{{id}}/materialize", f"{BASE}/{{id}}/approve", f"{BASE}/{{id}}/reject"]
CLI_WITH_ID = [f"{BASE}/cli/{{id}}/materialize", f"{BASE}/cli/{{id}}/run"]
WITHOUT_ID = [BASE, f"{BASE}/cli/request"]


def target(path, row):
    return path.replace("{id}", row["snapshot_id"])


@pytest.mark.parametrize("path", SESSION_WITH_ID + CLI_WITH_ID + WITHOUT_ID)
def test_a_retired_route_without_a_valid_login_is_401_and_changes_nothing(api_client, run, path):
    row = ai_source.create_snapshot(run, status="approved")

    anonymous = api_client().post(target(path, row), json={"reason": "x"})
    forged = api_client(token="not-a-token").post(target(path, row))

    assert anonymous.status_code == 401 and anonymous.json() == {"detail": "Not authenticated"}
    assert forged.status_code == 401 and RETIRED not in forged.text
    assert snapshots.get(row["snapshot_id"])["status"] == "approved"


@pytest.mark.parametrize("path", SESSION_WITH_ID)
def test_a_worker_token_on_a_session_only_retired_route_is_401(worker_client, run, path):
    row = ai_source.create_snapshot(run, status="requested")

    response = worker_client.post(target(path, row))

    assert response.status_code == 401 and RETIRED not in response.text
    assert snapshots.get(row["snapshot_id"])["status"] == "requested"


@pytest.mark.parametrize("path", SESSION_WITH_ID + CLI_WITH_ID)
def test_a_user_without_a_project_role_is_403_on_a_retired_route_of_a_snapshot(api_client, outsider, run, path):
    row = ai_source.create_snapshot(run, status="approved")

    response = api_client(outsider).post(target(path, row))

    assert response.status_code == 403 and RETIRED not in response.text
    assert snapshots.get(row["snapshot_id"])["status"] == "approved"


@pytest.mark.parametrize("path", WITHOUT_ID)
def test_a_retired_route_without_a_snapshot_id_is_410_for_any_signed_in_caller(api_client, outsider, worker_client, path):
    for caller in (api_client(outsider), worker_client):
        response = caller.post(path)

        assert response.status_code == 410 and response.json()["detail"]["code"] == RETIRED


@pytest.mark.parametrize("path", SESSION_WITH_ID + CLI_WITH_ID)
def test_an_unknown_snapshot_is_404_before_the_retired_route_answers(client, path):
    response = client.post(path.replace("{id}", "snap_missing"))

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("path", SESSION_WITH_ID + CLI_WITH_ID)
def test_a_worker_is_403_on_a_retired_route_of_a_snapshot_of_another_project(admin_user, worker_client, path):
    other = seed.projects.create_project(admin_user, name="otherproj")
    foreign_run = ai_source.create_cli_run(seed.flows.create_flow(other), admin_user)
    foreign = ai_source.create_snapshot(foreign_run, status="approved")

    response = worker_client.post(target(path, foreign))

    assert response.status_code == 403 and response.json() == {"detail": "Worker project mismatch"}
    assert snapshots.get(foreign["snapshot_id"])["status"] == "approved"


@pytest.mark.parametrize("state", ["requested", "approved", "rejected", "created", "failed", "deleted"])
def test_the_decision_routes_answer_410_for_a_request_in_any_state_and_keep_it_as_it_is(client, run, state):
    row = ai_source.create_snapshot(run, status=state, reason="not needed")
    before = snapshots.get(row["snapshot_id"])

    for path in SESSION_WITH_ID:
        answer = client.post(target(path, row), json={"rejection_reason": "x"})

        assert answer.status_code == 410 and answer.json()["detail"]["code"] == RETIRED
    assert snapshots.get(row["snapshot_id"]) == before


@pytest.mark.parametrize("body", [
    {"scope": "single_file", "requested_paths": ["notes/plan.txt"], "reason": "need it", "purpose": "review"},
    {"scope": "everything", "requested_paths": "not-a-list"},
    {},
])
def test_a_request_for_a_snapshot_is_410_whatever_the_body_says_and_stores_nothing(client, worker_client, flow, project, body):
    sent = dict(body, project_id=project["project_id"], group_id=flow["group_id"])

    from_session = client.post(BASE, json=sent)
    from_worker = worker_client.post(f"{BASE}/cli/request", json=sent)

    for answer in (from_session, from_worker):
        assert answer.status_code == 410 and answer.json()["detail"]["code"] == RETIRED
    assert snapshots.list_pending(project["project_id"]) == []


def test_pending_closes_the_waiting_requests_of_every_project_for_the_system_user(client, admin_user, run, project):
    other = seed.projects.create_project(admin_user, name="otherproj")
    other_run = ai_source.create_cli_run(seed.flows.create_flow(other), admin_user)
    kept = ai_source.create_snapshot(run, status="created")
    waiting = ai_source.create_snapshot(run, status="requested")
    elsewhere = ai_source.create_snapshot(other_run, status="approved")

    response = client.get(f"{BASE}/pending", params={"project_id": project["project_id"]})

    assert response.json() == {"ok": True, "requests": []}
    for row, origin in ((waiting, "requested"), (elsewhere, "approved")):
        closed = snapshots.get(row["snapshot_id"])
        assert closed["status"] == "rejected" and closed["failure_code"] == RETIRED and closed["rejected_at"]
        assert closed["failure_reason"] == "Legacy Snapshot approval is retired"
        [event] = ai_source.events(closed["project_id"], "snapshot_retired")
        assert event["actor_user_id"] == SYSTEM and (event["from_state"], event["to_state"]) == (origin, "rejected")
        assert event["metadata"]["snapshot_id"] == row["snapshot_id"] and event["metadata"]["retired_from"] == origin
        assert event["metadata"]["failure_code"] == RETIRED
    assert snapshots.get(kept["snapshot_id"])["status"] == "created"


def test_retiring_twice_closes_each_request_once(run, flow, admin_user, project):
    ai_source.create_snapshot(run, status="created")
    approved = ai_source.create_snapshot(run, status="approved")
    requested = ai_source.create_snapshot(ai_source.create_cli_run(flow, admin_user), status="requested")

    first = snapshot_request.retire_unmaterialized(SYSTEM)
    second = snapshot_request.retire_unmaterialized(SYSTEM)

    assert {row["snapshot_id"]: row["retired_from"] for row in first} == {
        requested["snapshot_id"]: "requested", approved["snapshot_id"]: "approved"}
    assert second == []
    events = ai_source.events(project["project_id"], "snapshot_retired")
    assert len(events) == 2 and {event["actor_user_id"] for event in events} == {SYSTEM}


@pytest.mark.parametrize("closer", ["retirement", "run close"])
def test_a_request_closed_by_the_server_is_rejected_without_a_human_reason(client, worker_client, run, closer):
    row = ai_source.create_snapshot(run, status="requested")
    if closer == "retirement":
        client.get(f"{BASE}/pending")
    else:
        materialization.cleanup_for_run(run["run_id"], SYSTEM)

    stored = snapshots.get(row["snapshot_id"])
    status = worker_client.get(f"{BASE}/cli/{row['snapshot_id']}/status")
    access = worker_client.post(f"{BASE}/cli/{row['snapshot_id']}/access", json={"operation": "status"})

    assert stored["status"] == "rejected" and stored["rejection_reason"] is None
    assert status.status_code == 200
    assert (status.json()["snapshot"]["status"], status.json()["snapshot"]["rejection_reason"]) == ("rejected", None)
    assert access.status_code == 409 and access.json()["detail"]["error"]["code"] == "snapshot_not_ready"
    assert access.json()["detail"]["error"]["details"]["rejection_reason"] is None


def test_created_snapshots_stay_listed_and_deletable_after_the_retirement(client, run, project):
    row = ai_source.publish_snapshot(run, {"a.txt": b"a\n"})
    client.get(f"{BASE}/pending")

    listed = client.get(f"{BASE}/active", params={"project_id": project["project_id"]})
    removed = client.post(f"{BASE}/{row['snapshot_id']}/cleanup")

    assert [item["snapshot_id"] for item in listed.json()["requests"]] == [row["snapshot_id"]]
    assert removed.status_code == 200 and removed.json()["request"]["status"] == "deleted"
    assert not ai_source.snapshot_dir(row).exists()


@pytest.mark.parametrize("error, call", [
    (snapshot_request.SnapshotRequestError, lambda: snapshot_request.create_request({}, "actor")),
    (snapshot_request.SnapshotRequestError, lambda: snapshot_request.decide("snap_x", "approved", "actor")),
    (snapshot_request.SnapshotRequestError, lambda: materialization.materialize("snap_x", "actor")),
    (snapshot_access.SnapshotAccessError,
     lambda: snapshot_access.execute({}, {"snapshot_id": "snap_x"}, remaining_sec=30)),
    (api_server.ToolError, lambda: api_server.request_source_snapshot({}, "", {})),
    (api_server.ToolError, lambda: api_server.run_source_snapshot({}, "", {}, 30)),
])
def test_creating_deciding_materializing_and_running_a_snapshot_are_retired_in_the_services(error, call):
    with pytest.raises(error) as caught:
        call()

    assert caught.value.status == 410
    assert (getattr(caught.value, "code", None) or caught.value.reason) == RETIRED
