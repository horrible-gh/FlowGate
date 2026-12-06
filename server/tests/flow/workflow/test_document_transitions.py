"""Document state transitions: ``POST /api/v1/documents/{doc_id}/transitions/{action}`` and its body form
``POST /api/v1/documents/transitions/{action}`` (user JWT). The table of the rules is ``pipeline/transition_rules.py``."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow, flow_workflow_locks

ALLOWED = [
    ("draft", "submit", "open"),
    ("draft", "workflow_decide", "open"),
    ("open", "approve", "approved"),
    ("open", "reject", "rejected"),
    ("open", "cancel", "cancelled"),
    ("draft", "cancel", "cancelled"),
    ("rejected", "resubmit", "open"),
    ("rejected", "redraft", "draft"),
    ("approved", "close", "closed"),
    ("in_review", "approve", "approved"),
    ("in_review", "reject", "rejected"),
    ("open", "child_created", "closed"),
]
FORBIDDEN = [
    ("draft", "approve"), ("draft", "reject"), ("open", "submit"), ("open", "close"), ("approved", "reject"),
    ("approved", "cancel"), ("rejected", "approve"), ("cancelled", "submit"), ("closed", "close"),
    ("closed", "resubmit"), ("open", "revive"),
]



def body_for(action):
    return {"comment": "Not what was asked."} if action == "reject" else {}


@pytest.mark.parametrize("current,action,expected", ALLOWED, ids=[f"{c}-{a}" for c, a, _ in ALLOWED])
def test_allowed_transition_moves_the_document(client, flow, admin_user, current, action, expected):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status=current)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/{action}", json=body_for(action))

    assert response.status_code == 200, response.text
    assert response.json()["document"]["status"] == expected


@pytest.mark.parametrize("current,action", FORBIDDEN, ids=[f"{c}-{a}" for c, a in FORBIDDEN])
def test_forbidden_transition_is_refused_and_keeps_the_status(client, flow, admin_user, current, action):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status=current)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/{action}", json=body_for(action))

    assert response.status_code == 409, response.text
    assert "Invalid transition" in response.json()["detail"]


def test_competing_rejection_between_read_and_swap_refuses_the_approval_and_keeps_the_winner(
        client, flow, admin_user, race_before_cas):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    race_before_cas(lambda: flow_workflow.set_document_status(document, "rejected"))

    response = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/approve", json={})

    assert response.status_code == 409, response.text
    assert "Concurrent transition conflict" in response.json()["detail"]
    assert flow_workflow.stored_document(document["doc_id"])["status"] == "rejected"


def test_approval_refused_by_a_competing_rejection_succeeds_when_retried_after_the_resubmission(
        client, flow, admin_user, race_before_cas):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    race_before_cas(lambda: flow_workflow.set_document_status(document, "rejected"))
    refused = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/approve", json={})

    resubmitted = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/resubmit", json={})
    retried = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/approve", json={})

    assert (refused.status_code, resubmitted.status_code, retried.status_code) == (409, 200, 200)
    assert retried.json()["document"]["status"] == "approved"
    assert flow_workflow.stored_document(document["doc_id"])["status"] == "approved"


def test_rejecting_needs_the_reason(client, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/reject", json={})

    assert response.status_code == 400, response.text
    assert "Comment required" in response.json()["detail"]


def test_body_form_moves_the_document_named_in_the_body(client, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="draft")

    response = client.post("/api/v1/documents/transitions/submit", json={"doc_id": document["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["status"] == "open"


def test_body_form_needs_the_document_id(client):
    assert client.post("/api/v1/documents/transitions/submit", json={}).status_code == 422


def test_transition_of_an_unknown_document_is_404(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.9999-N/transitions/submit", json={})

    assert response.status_code == 404, response.text


def test_submitting_the_root_requirement_starts_the_flow(client, flow, admin_user):
    root = seed.documents.create_document(flow, admin_user, type_code="R", status="draft")

    response = client.post(f"/api/v1/documents/{root['doc_id']}/transitions/submit", json={})
    rows = client.get(f"/api/v1/groups?project_id={flow['project_id']}").json()["groups"]

    assert response.status_code == 200, response.text
    assert next(row for row in rows if row["group_id"] == flow["group_id"])["status"] == "in_progress"


def test_submitting_a_question_makes_the_flow_clarify_and_approving_it_resumes(client, flow, admin_user):
    flow_workflow.set_group_status(flow, "in_progress")
    question = seed.documents.create_document(flow, admin_user, type_code="Q", status="draft")
    rows = lambda: client.get(f"/api/v1/groups?project_id={flow['project_id']}").json()["groups"]
    status = lambda: next(row for row in rows() if row["group_id"] == flow["group_id"])["status"]

    submitted = client.post(f"/api/v1/documents/{question['doc_id']}/transitions/submit", json={})
    clarifying = status()
    approved = client.post(f"/api/v1/documents/{question['doc_id']}/transitions/approve", json={})

    assert submitted.status_code == 200 and approved.status_code == 200, (submitted.text, approved.text)
    assert (clarifying, status()) == ("clarifying", "in_progress")


def test_viewer_may_not_submit_a_draft_of_another_user(api_client, client, viewer, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="draft")

    response = api_client(viewer).post(f"/api/v1/documents/{document['doc_id']}/transitions/submit", json={})

    assert response.status_code == 403, response.text
    assert client.post(f"/api/v1/documents/{document['doc_id']}/transitions/submit", json={}).status_code == 200


def test_viewer_may_not_approve(api_client, client, viewer, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")

    response = api_client(viewer).post(f"/api/v1/documents/{document['doc_id']}/transitions/approve", json={})

    assert response.status_code == 403, response.text
    assert client.post(f"/api/v1/documents/{document['doc_id']}/transitions/approve", json={}).status_code == 200


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_transition_refuses_who_has_no_role_on_the_project(api_client, outsider, flow, admin_user, who, status):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="draft")
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.post(f"/api/v1/documents/{document['doc_id']}/transitions/submit", json={})

    assert response.status_code == status


# ── an AI run holds the Flow ──

def test_a_document_of_a_flow_an_ai_run_holds_moves_again_once_the_lease_is_released(client, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="draft")
    lease = flow_workflow_locks.hold_flow(flow)

    refused = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/submit", json={})
    kept = flow_workflow.stored_document(document["doc_id"])["status"]
    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    retried = client.post(f"/api/v1/documents/{document['doc_id']}/transitions/submit", json={})

    assert refused.status_code == 423, refused.text
    assert refused.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED" and refused.json()["error"]["run_id"] == lease["run_id"]
    assert kept == "draft"
    assert (released.status_code, retried.status_code) == (200, 200)
    assert retried.json()["document"]["status"] == "open"


def test_body_form_is_refused_while_an_ai_run_holds_the_flow_and_keeps_the_document(client, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    flow_workflow_locks.hold_flow(flow)

    response = client.post("/api/v1/documents/transitions/approve", json={"doc_id": document["doc_id"]})

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"
    assert flow_workflow.stored_document(document["doc_id"])["status"] == "open"
