"""Rejection reason and result registration of a document: ``PATCH /api/v1/documents/{doc_id}/rejection_reason`` and its body
form ``PATCH /api/v1/documents/rejection_reason`` (document.reject), ``POST /api/v1/documents/{doc_id}/register_result`` and
its body form ``POST /api/v1/documents/register_result`` (document.update)."""
import json

import pytest

from testkit import seed
from testkit.seed import flow_workflow


@pytest.fixture
def rejected(client, flow, admin_user):
    """A document the admin rejected with the reason "First reason"."""
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")
    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/reject",
                           json={"comment": "First reason"})
    assert response.status_code == 200, response.text
    return document


# ── rejection reason ──

def test_correcting_the_reason_rewrites_the_latest_rejection_without_adding_one(client, rejected):
    response = client.patch(f"/api/v1/documents/{rejected['doc_id']}/rejection_reason", json={"reason": "  Better reason  "})

    assert response.status_code == 200, response.text
    document = response.json()["document"]
    history = json.loads(document["rejection_history"])
    assert document["rejection_reason"] == "Better reason" and len(history) == 1
    assert history[0]["reason"] == "Better reason"
    assert [c["previous_reason"] for c in history[0]["corrections"]] == ["First reason"]


@pytest.mark.xfail(strict=True, reason="server bug: PATCH /api/v1/documents/rejection_reason answers 404 Resource not found instead of correcting the reason")
def test_correcting_by_body_form_names_the_document_in_the_body(client, rejected):
    response = client.patch("/api/v1/documents/rejection_reason", json={"doc_id": rejected["doc_id"], "reason": "Body form"})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["rejection_reason"] == "Body form"


def test_correcting_to_a_blank_reason_is_refused(client, rejected):
    response = client.patch(f"/api/v1/documents/{rejected['doc_id']}/rejection_reason", json={"reason": "   "})

    assert response.status_code == 400, response.text
    assert "must not be empty" in response.json()["detail"]


def test_correcting_without_the_reason_is_an_input_error(client, rejected):
    assert client.patch(f"/api/v1/documents/{rejected['doc_id']}/rejection_reason", json={}).status_code == 422


def test_correcting_a_document_that_is_not_rejected_is_refused(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")

    response = client.patch(f"/api/v1/documents/{document['doc_id']}/rejection_reason", json={"reason": "Late"})

    assert response.status_code == 409, response.text
    assert "is not currently rejected" in response.json()["detail"]


def test_correcting_a_rejection_that_left_no_history_is_refused(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="rejected")

    response = client.patch(f"/api/v1/documents/{document['doc_id']}/rejection_reason", json={"reason": "Late"})

    assert response.status_code == 409, response.text
    assert "no rejection history" in response.json()["detail"]


def test_correcting_the_reason_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.patch(f"/api/v1/documents/{unknown_doc_id}/rejection_reason", json={"reason": "Late"})

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_correcting_the_reason_refuses_who_may_not_reject(api_client, outsider, viewer, rejected, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.patch(f"/api/v1/documents/{rejected['doc_id']}/rejection_reason", json={"reason": "Not mine"})

    assert response.status_code == status


# ── register result ──

def test_registering_a_result_returns_the_document(client, decided):
    response = client.post(f"/api/v1/documents/{decided['doc_id']}/register_result")

    assert response.status_code == 201, response.text
    assert response.json()["document"]["doc_id"] == decided["doc_id"]


def test_registering_by_body_form_names_the_document_in_the_body(client, decided):
    response = client.post("/api/v1/documents/register_result", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 201, response.text
    assert response.json()["document"]["doc_id"] == decided["doc_id"]


def test_registering_fills_the_head_step_and_leaves_a_review_state_that_has_no_submit_alone(client, decided):
    before = flow_workflow.stored_document(decided["doc_id"])["doc_review_status"]

    response = client.post(f"/api/v1/documents/{decided['doc_id']}/register_result")

    head = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"][0]
    assert response.status_code == 201, response.text
    assert head["result_doc_id"] == decided["doc_id"]
    assert before == "wf_in_progress"
    assert flow_workflow.stored_document(decided["doc_id"])["doc_review_status"] == before


@pytest.mark.parametrize("before,after", [("rejected", "revised"), ("approved", "pending_review")])
def test_registering_again_moves_a_rejected_document_to_revised_and_an_approved_one_back_to_review(
        client, decided, before, after):
    flow_workflow.set_review_status(decided, before)

    response = client.post(f"/api/v1/documents/{decided['doc_id']}/register_result")

    head = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"][0]
    assert response.status_code == 201, response.text
    assert head["result_doc_id"] == decided["doc_id"]
    assert flow_workflow.stored_document(decided["doc_id"])["doc_review_status"] == after


def test_registering_needs_a_decided_workflow(client, root):
    response = client.post(f"/api/v1/documents/{root['doc_id']}/register_result")

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Workflow sequence not found."


def test_registering_body_form_needs_the_document_id(client):
    assert client.post("/api/v1/documents/register_result", json={}).status_code == 422


def test_registering_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post(f"/api/v1/documents/{unknown_doc_id}/register_result")

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_registering_refuses_who_may_not_update(api_client, outsider, viewer, decided, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.post(f"/api/v1/documents/{decided['doc_id']}/register_result")

    assert response.status_code == status
