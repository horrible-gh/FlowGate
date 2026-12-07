"""Group (Flow) state transitions: ``POST /api/v1/groups/{gid}/transitions/{action}`` (user JWT; the action decides
which permission is needed). The table of the rules is ``pipeline/transition_rules.py``."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow, flow_workflow_locks

ALLOWED = [
    ("draft", "start", "in_progress"),
    ("in_progress", "clarify", "clarifying"),
    ("clarifying", "resume", "in_progress"),
    ("in_progress", "approve", "approved"),
    ("clarifying", "approve", "approved"),
    ("approved", "close", "closed"),
]
FORBIDDEN = [
    ("draft", "approve"), ("draft", "close"), ("draft", "clarify"), ("in_progress", "resume"),
    ("in_progress", "close"), ("clarifying", "start"), ("approved", "clarify"), ("closed", "close"),
    ("closed", "start"), ("in_progress", "reopen"),
]


def status_of(client, flow):
    rows = client.get(f"/api/v1/groups?project_id={flow['project_id']}").json()["groups"]
    return next(row for row in rows if row["group_id"] == flow["group_id"])["status"]


@pytest.mark.parametrize("current,action,expected", ALLOWED, ids=[f"{c}-{a}" for c, a, _ in ALLOWED])
def test_allowed_transition_moves_the_flow(client, flow, current, action, expected):
    flow_workflow.set_group_status(flow, current)

    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/{action}", json={})

    assert response.status_code == 200, response.text
    assert response.json()["group"]["status"] == expected
    assert status_of(client, flow) == expected


def test_closing_stamps_when_the_flow_closed(client, flow):
    flow_workflow.set_group_status(flow, "approved")

    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/close", json={})

    assert response.status_code == 200, response.text
    assert response.json()["group"]["closed_at"]


def test_approving_lists_the_documents_still_open(client, flow, admin_user):
    open_document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    flow_workflow.set_group_status(flow, "in_progress")

    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/approve", json={})

    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == [open_document["doc_id"]]


@pytest.mark.parametrize("current,action", FORBIDDEN, ids=[f"{c}-{a}" for c, a in FORBIDDEN])
def test_forbidden_transition_is_refused_and_keeps_the_status(client, flow, current, action):
    flow_workflow.set_group_status(flow, current)

    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/{action}", json={})

    assert response.status_code == 409, response.text
    assert "Invalid transition" in response.json()["detail"]
    assert status_of(client, flow) == current


def test_transition_of_an_unknown_flow_is_404(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}9/transitions/start", json={})

    assert response.status_code == 404, response.text


def test_transition_comment_must_be_text(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={"comment": {"a": 1}})

    assert response.status_code == 422, response.text


def test_viewer_may_not_start_a_flow(api_client, client, viewer, flow):
    response = api_client(viewer).post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert response.status_code == 403, response.text
    assert status_of(client, flow) == "draft"


def test_viewer_may_not_close_a_flow(api_client, client, viewer, flow):
    flow_workflow.set_group_status(flow, "approved")

    response = api_client(viewer).post(f"/api/v1/groups/{flow['group_id']}/transitions/close", json={})

    assert response.status_code == 403, response.text
    assert status_of(client, flow) == "approved"


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_transition_refuses_who_has_no_role_on_the_project(api_client, outsider, flow, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert response.status_code == status


# ── an AI run holds the Flow ──

def test_a_flow_an_ai_run_holds_refuses_a_transition_and_keeps_its_status(client, flow):
    lease = flow_workflow_locks.hold_flow(flow)

    response = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert response.status_code == 423, response.text
    error = response.json()["error"]
    assert (error["code"], error["group_id"], error["run_id"]) == ("GROUP_AI_RUN_LOCKED", flow["group_id"], lease["run_id"])
    assert error["run_live"] is False
    assert error["message"] == "Modification not allowed while an AI run owns this group."
    assert status_of(client, flow) == "draft"


def test_the_transition_goes_through_once_the_lease_of_a_stopped_run_is_released(client, flow):
    lease = flow_workflow_locks.hold_flow(flow)
    refused = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    resumed = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert (refused.status_code, released.status_code, resumed.status_code) == (423, 200, 200)
    assert released.json() == {"ok": True, "group_id": flow["group_id"], "run_id": lease["run_id"], "released": True}
    assert resumed.json()["group"]["status"] == "in_progress"
    assert flow_workflow_locks.lease_of(flow) is None


def test_the_lease_of_a_live_run_cannot_be_released_until_the_run_ends(client, flow, ai_runs):
    lease = flow_workflow_locks.hold_flow(flow)
    ai_runs.add(flow, lease["run_id"])
    live = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    kept = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    ai_runs.finish(lease["run_id"])
    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    resumed = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert live.status_code == 423 and live.json()["error"]["run_live"] is True
    assert kept.status_code == 409 and "run_still_live" in kept.text
    assert (released.status_code, resumed.status_code) == (200, 200)
    assert status_of(client, flow) == "in_progress"


def test_a_lease_on_one_flow_leaves_the_other_flows_of_the_project_free(client, project, flow):
    other = seed.flows.create_flow(project)
    flow_workflow_locks.hold_flow(flow)

    free = client.post(f"/api/v1/groups/{other['group_id']}/transitions/start", json={})
    held = client.post(f"/api/v1/groups/{flow['group_id']}/transitions/start", json={})

    assert (free.status_code, held.status_code) == (200, 423)
    assert free.json()["group"]["status"] == "in_progress" and status_of(client, flow) == "draft"
