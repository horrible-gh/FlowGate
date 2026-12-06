"""Snapshot list and detail routes, and the routes that were retired (410)."""
import pytest

from flowgate.ai.source.repository import snapshot_requests as snapshots
from testkit.seed import ai_source



def test_pending_retires_waiting_requests_once_and_lists_nothing(client, run, project):
    approved = ai_source.create_snapshot(run, status="approved")
    kept = ai_source.create_snapshot(run, status="created")
    waiting = ai_source.create_snapshot(run, status="requested")

    first = client.get(f"/api/v1/snapshots/pending")
    second = client.get(f"/api/v1/snapshots/pending")

    assert first.status_code == 200 and first.json() == {"ok": True, "requests": []}
    assert second.json() == {"ok": True, "requests": []}
    for row in (waiting, approved):
        closed = snapshots.get(row["snapshot_id"])
        assert closed["status"] == "rejected" and closed["failure_code"] == "snapshot_feature_retired"
    assert snapshots.get(kept["snapshot_id"])["status"] == "created"
    retired = ai_source.events(project["project_id"], "snapshot_retired")
    assert sorted((event["from_state"], event["to_state"]) for event in retired) == [
        ("approved", "rejected"), ("requested", "rejected")]


def test_pending_needs_a_session(api_client):
    response = api_client().get(f"/api/v1/snapshots/pending")

    assert response.status_code == 401


def test_pending_of_a_project_the_user_may_not_read_is_403_and_of_no_project_is_404(api_client, outsider, project):
    refused = api_client(outsider).get(f"/api/v1/snapshots/pending", params={"project_id": project["project_id"]})
    missing = api_client(outsider).get(f"/api/v1/snapshots/pending", params={"project_id": "no-such-project"})

    assert refused.status_code == 403
    assert missing.status_code == 404 and missing.json() == {"detail": "Resource not found"}


def test_active_lists_only_created_snapshots_of_the_project(client, run, project):
    ai_source.create_snapshot(run, status="rejected")
    ai_source.create_snapshot(run, status="deleted")
    created = ai_source.create_snapshot(run, status="created")
    ai_source.create_snapshot(run, status="requested")

    response = client.get(f"/api/v1/snapshots/active", params={"project_id": project["project_id"]})

    assert response.status_code == 200 and response.json()["ok"] is True
    assert [row["snapshot_id"] for row in response.json()["requests"]] == [created["snapshot_id"]]
    assert response.json()["requests"][0]["status"] == "created"


def test_active_of_a_group_rechecks_freshness_and_the_plain_list_does_not(client, live):
    snapshot = live.snapshot()
    ai_source.edit_keeping_mtime(live.slot.path / "notes/plan.txt", b"plan v2\n")
    project_id, group_id = live.slot.project_id, live.slot.group_id

    plain = client.get(f"/api/v1/snapshots/active", params={"project_id": project_id})
    scoped = client.get(f"/api/v1/snapshots/active", params={"project_id": project_id, "group_id": group_id})

    assert plain.json()["requests"][0]["stale"] is False
    assert scoped.json()["requests"][0]["stale"] is True
    assert scoped.json()["requests"][0]["snapshot_id"] == snapshot["snapshot_id"]
    assert snapshots.get(snapshot["snapshot_id"])["stale"] is True


def test_active_without_a_session_is_401_and_for_a_foreign_project_is_403_or_404(api_client, outsider, project):
    anonymous = api_client().get(f"/api/v1/snapshots/active")
    refused = api_client(outsider).get(f"/api/v1/snapshots/active", params={"project_id": project["project_id"]})
    unknown = api_client(outsider).get(f"/api/v1/snapshots/active", params={"group_id": "no-such-flow"})

    assert anonymous.status_code == 401
    assert refused.status_code == 403
    assert unknown.status_code == 404


def test_detail_returns_the_snapshot_with_its_freshness(client, run):
    stale = ai_source.publish_snapshot(run, {"a.txt": b"a\n"}, stale=True)

    response = client.get(f"/api/v1/snapshots/{stale['snapshot_id']}")

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True
    assert body["request"]["snapshot_id"] == stale["snapshot_id"]
    assert (body["request"]["status"], body["request"]["stale"], body["request"]["available"]) == ("created", True, True)


def test_detail_of_a_snapshot_whose_folder_is_gone_is_not_available(client, run):
    row = ai_source.create_snapshot(run, status="created")

    response = client.get(f"/api/v1/snapshots/{row['snapshot_id']}")

    assert response.status_code == 200
    assert response.json()["request"]["available"] is False
    assert response.json()["request"]["integrity_error"] == "snapshot_missing"


def test_detail_of_a_snapshot_that_is_not_created_is_reported_as_stored(client, run):
    row = ai_source.create_snapshot(run, status="rejected", reason="not needed")

    response = client.get(f"/api/v1/snapshots/{row['snapshot_id']}")

    assert response.status_code == 200
    assert (response.json()["request"]["status"], response.json()["request"]["available"]) == ("rejected", False)
    assert response.json()["request"]["rejection_reason"] == "not needed"


def test_detail_is_refused_without_a_session_or_project_role_and_for_an_unknown_id(api_client, outsider, run):
    row = ai_source.create_snapshot(run, status="created")
    path = f"/api/v1/snapshots/{row['snapshot_id']}"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403
    unknown = api_client(outsider).get(f"/api/v1/snapshots/snap_missing")
    assert unknown.status_code == 404 and unknown.json() == {"detail": "Resource not found"}


def test_retired_routes_answer_410_even_without_a_body(client, worker_client, run):
    row = ai_source.create_snapshot(run, status="approved")
    sid = row["snapshot_id"]

    answers = {
        "POST /snapshots": client.post("/api/v1/snapshots"),
        "POST /{id}/materialize": client.post(f"/api/v1/snapshots/{sid}/materialize"),
        "POST /{id}/approve": client.post(f"/api/v1/snapshots/{sid}/approve"),
        "POST /{id}/reject": client.post(f"/api/v1/snapshots/{sid}/reject"),
        "POST /cli/request": worker_client.post("/api/v1/snapshots/cli/request"),
        "POST /cli/{id}/materialize": worker_client.post(f"/api/v1/snapshots/cli/{sid}/materialize"),
        "POST /cli/{id}/run": worker_client.post(f"/api/v1/snapshots/cli/{sid}/run"),
    }

    assert {name: answer.status_code for name, answer in answers.items()} == {name: 410 for name in answers}
    assert {answer.json()["detail"]["code"] for answer in answers.values()} == {"snapshot_feature_retired"}
    assert snapshots.get(sid)["status"] == "approved"



def test_a_rejected_request_cannot_be_approved_again(client, run):
    row = ai_source.create_snapshot(run, status="rejected", reason="not needed")

    approved = client.post(f"/api/v1/snapshots/{row['snapshot_id']}/approve")

    assert approved.status_code == 410
    after = snapshots.get(row["snapshot_id"])
    assert after["status"] == "rejected" and after["rejection_reason"] == "not needed"
