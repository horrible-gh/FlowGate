"""Requests that hand an AI worker a token and a prompt: ``POST /api/v1/workflow/decision-request``,
``POST /api/v1/workflow/sequence-edit-request`` and ``POST /api/v1/documents/review-request`` (a user session; the first two
need the project's read and update grants)."""
import pytest

from testkit import seed


# ── decision request ──

def test_decision_request_hands_out_a_decide_token_for_the_root(client, root):
    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["doc_ref"], body["action_scope"], body["continuous"]) == (root["doc_id"], "workflow_decide", False)
    assert body["raw_token"] and body["mention"] and body["group_id"] == root["group_id"]


def test_decision_request_for_a_continuous_run_says_so(client, root):
    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"], "continuous": True})

    assert response.status_code == 201, response.text
    assert response.json()["continuous"] is True


def test_decision_request_for_a_decided_workflow_is_already_decided(client, decided):
    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "already_decided", "doc_id": decided["doc_id"]}


def test_decision_request_for_a_document_that_is_not_a_root_is_refused(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": note["doc_id"]})

    assert response.status_code == 400, response.text
    assert response.json()["error"] == "workflow_decision_requires_root"


def test_decision_request_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": unknown_doc_id})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_decision_request_needs_the_document_id(client):
    assert client.post("/api/v1/workflow/decision-request", json={}).status_code == 422


def test_decision_request_is_for_a_user_session_not_a_worker_token(api_client, root, admin_user):
    token = seed.tokens.issue_worker_token(root, admin_user)

    response = api_client(token=token["raw_token"]).post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "user_session_required"}


def test_decision_request_needs_the_update_grant(api_client, viewer, root):
    response = api_client(viewer).post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "workflow_decision_permission_denied"}


def test_decision_request_refuses_a_caller_without_a_session(api_client, root):
    assert api_client().post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]}).status_code == 401


# ── sequence edit request ──

def test_sequence_edit_request_hands_out_an_edit_token_for_a_decided_workflow(client, decided):
    response = client.post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["doc_ref"], body["action_scope"]) == (decided["doc_id"], "workflow_sequence_edit")
    assert body["raw_token"] and body["mention"]


def test_sequence_edit_request_before_the_decision_is_sequence_not_decided(client, root):
    response = client.post("/api/v1/workflow/sequence-edit-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "sequence_not_decided", "doc_id": root["doc_id"]}


def test_sequence_edit_request_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post("/api/v1/workflow/sequence-edit-request", json={"doc_id": unknown_doc_id})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_sequence_edit_request_needs_the_document_id(client):
    assert client.post("/api/v1/workflow/sequence-edit-request", json={}).status_code == 422


def test_sequence_edit_request_is_for_a_user_session_not_a_worker_token(api_client, decided, admin_user):
    token = seed.tokens.issue_worker_token(decided, admin_user)

    response = api_client(token=token["raw_token"]).post("/api/v1/workflow/sequence-edit-request",
                                                         json={"doc_id": decided["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "user_session_required"}


def test_sequence_edit_request_needs_the_update_grant(api_client, viewer, decided):
    response = api_client(viewer).post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "workflow_decision_permission_denied"}


def test_sequence_edit_request_refuses_a_caller_without_a_session(api_client, decided):
    response = api_client().post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 401, response.text


# ── review request ──

def test_review_request_hands_out_a_review_token_for_the_document(client, flow, admin_user):
    report = seed.documents.create_document(flow, admin_user, type_code="TR", status="open")

    response = client.post("/api/v1/documents/review-request", json={"doc_id": report["doc_id"]})

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["doc_ref"], body["action_scope"], body["group_id"]) == (report["doc_id"], "review", flow["group_id"])
    assert body["token"] and body["mention"]


def test_review_request_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post("/api/v1/documents/review-request", json={"doc_id": unknown_doc_id})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_review_request_needs_the_document_id(client):
    assert client.post("/api/v1/documents/review-request", json={}).status_code == 422


def test_review_request_refuses_a_caller_without_a_session(api_client, root):
    response = api_client().post("/api/v1/documents/review-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 401, response.text
