"""Document review transitions: ``POST /api/v1/documents/{doc_id}/review_transitions/{action}`` and its body form
``POST /api/v1/documents/review_transitions/{action}`` (user JWT). The table is ``DOC_REVIEW_TRANSITIONS`` in
``pipeline/transition_rules.py``; approving needs a body and reject needs the reason."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

ALLOWED = [
    ("pending_review", "approve", "approved"),
    ("pending_review", "reject", "rejected"),
    ("revised", "approve", "approved"),
    ("revised", "reject", "rejected"),
    ("rejected", "mark_revised", "pending_review"),
    ("approved", "mark_revised", "pending_review"),
    (None, "submit", "pending_review"),
    ("approved", "submit", "pending_review"),
    ("rejected", "submit", "revised"),
]
FORBIDDEN = [
    (None, "approve"), (None, "reject"), (None, "mark_revised"), ("pending_review", "mark_revised"),
    ("pending_review", "submit"), ("approved", "reject"), ("approved", "approve"), ("rejected", "approve"),
    ("rejected", "reject"), ("revised", "mark_revised"), ("pending_review", "reopen"),
]
ids = lambda pairs: [f"{c or 'none'}-{a}" for c, a, *_ in pairs]


def body_for(action):
    return {"comment": "Not what was asked."} if action == "reject" else {}


@pytest.mark.parametrize("current,action,expected", ALLOWED, ids=ids(ALLOWED))
def test_allowed_transition_moves_the_review_status(client, flow, admin_user, current, action, expected):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status=current)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/{action}", json=body_for(action))

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_review_status"] == expected


def test_rejecting_keeps_the_reason_in_the_rejection_history(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/reject",
                           json={"comment": "Missing the error cases."})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["rejection_reason"] == "Missing the error cases."
    assert "Missing the error cases." in response.json()["document"]["rejection_history"]


@pytest.mark.parametrize("current,action", FORBIDDEN, ids=ids(FORBIDDEN))
def test_forbidden_transition_is_refused(client, flow, admin_user, current, action):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status=current)

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/{action}", json=body_for(action))

    assert response.status_code == 409, response.text
    assert "Invalid review transition" in response.json()["detail"]


def test_rejecting_needs_the_reason(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/reject", json={})

    assert response.status_code == 400, response.text
    assert "Comment required" in response.json()["detail"]


def test_approving_a_document_with_an_empty_body_is_refused(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, body="\n", doc_review_status="pending_review")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 409, response.text


def test_approving_a_document_that_is_not_the_workflow_head_is_refused(client, flow, admin_user, decided):
    first = flow_workflow.filed_document(flow, admin_user, type_code="T", doc_review_status="pending_review")
    later = flow_workflow.filed_document(flow, admin_user, type_code="TR", doc_review_status="pending_review")
    assert client.post(f"/api/v1/documents/{first['doc_id']}/workflow/recover", json={}).status_code == 200
    assert client.post(f"/api/v1/documents/{later['doc_id']}/workflow/recover", json={"item_seq": 2}).status_code == 200

    response = client.post(f"/api/v1/documents/{later['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 409, response.text


def test_body_form_moves_the_document_named_in_the_body(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")

    response = client.post("/api/v1/documents/review_transitions/approve", json={"doc_id": document["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_review_status"] == "approved"


def test_body_form_needs_the_document_id(client):
    assert client.post("/api/v1/documents/review_transitions/approve", json={}).status_code == 422


def test_review_transition_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post(f"/api/v1/documents/{unknown_doc_id}/review_transitions/approve", json={})

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("action,current", [("approve", "pending_review"), ("reject", "pending_review"),
                                            ("mark_revised", "rejected")])
def test_viewer_may_not_change_the_review_status(api_client, viewer, flow, admin_user, action, current):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status=current)

    response = api_client(viewer).post(f"/api/v1/documents/{document['doc_id']}/review_transitions/{action}",
                                       json=body_for(action))

    assert response.status_code == 403, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_review_transition_refuses_who_has_no_role_on_the_project(api_client, outsider, flow, admin_user, who, status):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == status
