"""Permission refusals of the write routes that come in two request forms (a path form and a body or query form): each form is
called on its own, because each one reads the caller and the document by its own route. Session routes answer 401 without a
login and 403 without the project grant; bearer routes (decide, advance) answer 401 without a token and 403 to a worker
token of a user who may not read the project. A refused call changes nothing.

A person's login token on a bearer route is held to the person's project role: a user with no role is refused everywhere, and
a viewer may not decide or advance. The calls are made on a Flow no AI run holds and that the Graph does not own, so a
refusal can only come from the permission check."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow
from testkit.seed.flow_workflow_permission import (
    BEARER, SESSION, STEP, bearer_caller, decided_state, session_caller, workflow_state)


# ── session routes: the body form of the document routes ──

@pytest.mark.parametrize("who,status", SESSION)
def test_the_body_form_of_a_transition_refuses_who_may_not_approve(api_client, outsider, viewer, flow, admin_user, who, status):
    document = seed.documents.create_document(flow, admin_user, type_code="N", status="open")
    caller = session_caller(api_client, outsider, viewer, who)

    response = caller.post("/api/v1/documents/transitions/approve", json={"doc_id": document["doc_id"]})

    assert response.status_code == status
    assert flow_workflow.stored_document(document["doc_id"])["status"] == "open"


@pytest.mark.parametrize("who,status", SESSION)
def test_the_body_form_of_a_review_transition_refuses_who_may_not_approve(api_client, outsider, viewer, flow, admin_user, who, status):
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")
    caller = session_caller(api_client, outsider, viewer, who)

    response = caller.post("/api/v1/documents/review_transitions/approve", json={"doc_id": document["doc_id"]})

    assert response.status_code == status
    assert flow_workflow.stored_document(document["doc_id"])["doc_review_status"] == "pending_review"


@pytest.mark.parametrize("who,status", SESSION)
def test_the_body_form_of_a_result_registration_refuses_who_may_not_update(api_client, client, outsider, viewer, decided, who, status):
    caller = session_caller(api_client, outsider, viewer, who)

    response = caller.post("/api/v1/documents/register_result", json={"doc_id": decided["doc_id"]})

    assert response.status_code == status
    rows = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"]
    assert rows[0]["result_doc_id"] is None


# ── bearer routes: decide ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_body_form_of_decide_refuses_a_caller_without_access_and_leaves_the_workflow_undecided(
        api_client, client, outsider, viewer, root, who, status):
    caller = bearer_caller(api_client, outsider, viewer, root, who)
    before = workflow_state(client, root)

    response = caller.post("/api/v1/workflow/decide", json={"doc_id": root["doc_id"], "doc_class": "R", "sequence": [STEP]})

    assert response.status_code == status, response.text
    assert decided_state(client, root)["decided"] is False
    assert workflow_state(client, root) == before


@pytest.mark.parametrize("who,status", BEARER)
def test_the_path_form_of_decide_refuses_a_caller_without_access_and_leaves_the_workflow_undecided(
        api_client, client, outsider, viewer, root, who, status):
    caller = bearer_caller(api_client, outsider, viewer, root, who)
    before = workflow_state(client, root)

    response = caller.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == status, response.text
    assert decided_state(client, root)["decided"] is False
    assert workflow_state(client, root) == before


# ── bearer routes: advance ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_body_form_of_advance_refuses_a_caller_without_access_and_hands_out_no_token(
        api_client, client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)
    before = workflow_state(client, decided)

    response = caller.post("/api/v1/workflow/advance", json={"doc_id": decided["doc_id"]})

    assert response.status_code == status, response.text
    assert decided_state(client, decided)["head"]["status"] == "pending"
    assert workflow_state(client, decided) == before


@pytest.mark.parametrize("who,status", BEARER)
def test_the_path_form_of_advance_refuses_a_caller_without_access_and_hands_out_no_token(
        api_client, client, outsider, viewer, decided, who, status):
    caller = bearer_caller(api_client, outsider, viewer, decided, who)
    before = workflow_state(client, decided)

    response = caller.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == status, response.text
    assert decided_state(client, decided)["head"]["status"] == "pending"
    assert workflow_state(client, decided) == before
