"""Permission refusals of the workflow reads (head, sequence), of the sequence edit and of the requests for a review, a
decision or an edit. The bearer routes answer 401 without a token and 403 to a worker token of a user who may not read the
project. A viewer may read the workflow but may not edit it, nor hand out a review token. The calls are made on a Flow no AI
run holds and that the Graph does not own, so a refusal can only come from the permission check."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow
from testkit.seed.flow_workflow_permission import (
    BEARER, BEARER_READ, bearer_caller, workflow_state)


# ── bearer routes: head and sequence reads ──

@pytest.mark.parametrize("who,status", BEARER_READ)
def test_the_query_form_of_head_refuses_a_caller_without_access(api_client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)

    response = caller.get(f"/api/v1/workflow/head?doc_id={decided['doc_id']}")

    assert response.status_code == status, response.text


@pytest.mark.parametrize("who,status", BEARER_READ)
def test_the_path_form_of_head_refuses_a_caller_without_access(api_client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)

    response = caller.get(f"/api/v1/workflow/{decided['doc_id']}/head")

    assert response.status_code == status, response.text


@pytest.mark.parametrize("who,status", BEARER_READ)
def test_the_path_form_of_sequence_refuses_a_caller_without_access(api_client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)

    response = caller.get(f"/api/v1/workflow/{decided['doc_id']}/sequence")

    assert response.status_code == status, response.text


@pytest.mark.parametrize("who,status", BEARER_READ)
def test_the_query_form_of_sequence_refuses_a_caller_without_access(api_client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)

    response = caller.get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}")

    assert response.status_code == status, response.text


# ── bearer routes: sequence edit, review request and the requests for a decision or an edit ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_sequence_edit_refuses_a_caller_without_access_and_keeps_the_steps(
        api_client, client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)
    before = workflow_state(client, decided)

    response = caller.patch("/api/v1/workflow/sequence", json={"doc_id": decided["doc_id"], "items": [
        {"type": "N", "label": "Look around"}]})

    assert response.status_code == status, response.text
    rows = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"]
    assert [row["type"] for row in rows] == ["T", "TR"]
    assert workflow_state(client, decided) == before


@pytest.mark.parametrize("who,status", BEARER)
def test_the_review_request_refuses_a_caller_without_access_and_hands_out_no_token(
        api_client, client, outsider, viewer, flow, admin_user, who, status):
    report = seed.documents.create_document(flow, admin_user, type_code="TR", status="open")
    caller = bearer_caller(api_client, outsider, viewer, report, who)
    before = workflow_state(client, report)

    response = caller.post("/api/v1/documents/review-request", json={"doc_id": report["doc_id"]})

    assert response.status_code == status, response.text
    stored = flow_workflow.stored_document(report["doc_id"])
    assert (stored["status"], stored["doc_review_status"]) == ("open", report["doc_review_status"])
    assert workflow_state(client, report) == before


def test_the_decision_request_refuses_a_signed_in_user_with_no_role_on_the_project(api_client, outsider, root):
    response = api_client(outsider).post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}


def test_the_sequence_edit_request_refuses_a_signed_in_user_with_no_role_on_the_project(api_client, outsider, decided):
    response = api_client(outsider).post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}
