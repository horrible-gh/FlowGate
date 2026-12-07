"""Permission refusals of the routes that come in two request forms (a path form and a body or query form): each form is called
on its own, because each one reads the caller and the document by its own route. Session routes answer 401 without a login
and 403 without the project grant; bearer routes (decide, advance, head, sequence) answer 401 without a token and 403 to a
worker token of a user who may not read the project. A refused call changes nothing."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

STEP = {"id": 1, "type": "T", "label": "Build it"}
SESSION = [("anonymous", 401), ("outsider", 403), ("viewer", 403)]
BEARER = [("anonymous", 401), ("outsider-worker", 403)]


def session_caller(api_client, outsider, viewer, who):
    return {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]


def bearer_caller(api_client, outsider, document, who):
    if who == "anonymous":
        return api_client()
    return api_client(token=seed.tokens.issue_worker_token(document, outsider)["raw_token"])


def decided_state(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/head").json()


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
        api_client, client, outsider, root, who, status):
    caller = bearer_caller(api_client, outsider, root, who)

    response = caller.post("/api/v1/workflow/decide", json={"doc_id": root["doc_id"], "doc_class": "R", "sequence": [STEP]})

    assert response.status_code == status, response.text
    assert decided_state(client, root)["decided"] is False


@pytest.mark.parametrize("who,status", BEARER)
def test_the_path_form_of_decide_refuses_a_caller_without_access_and_leaves_the_workflow_undecided(
        api_client, client, outsider, root, who, status):
    caller = bearer_caller(api_client, outsider, root, who)

    response = caller.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == status, response.text
    assert decided_state(client, root)["decided"] is False


# ── bearer routes: advance ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_body_form_of_advance_refuses_a_caller_without_access_and_hands_out_no_token(
        api_client, client, outsider, decided, who, status):
    caller = bearer_caller(api_client, outsider, decided, who)

    response = caller.post("/api/v1/workflow/advance", json={"doc_id": decided["doc_id"]})

    assert response.status_code == status, response.text
    assert decided_state(client, decided)["head"]["status"] == "pending"


# ── bearer routes: head and sequence reads ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_query_form_of_head_refuses_a_caller_without_access(api_client, outsider, decided, who, status):
    caller = bearer_caller(api_client, outsider, decided, who)

    response = caller.get(f"/api/v1/workflow/head?doc_id={decided['doc_id']}")

    assert response.status_code == status, response.text


@pytest.mark.parametrize("who,status", BEARER)
def test_the_path_form_of_sequence_refuses_a_caller_without_access(api_client, outsider, decided, who, status):
    caller = bearer_caller(api_client, outsider, decided, who)

    response = caller.get(f"/api/v1/workflow/{decided['doc_id']}/sequence")

    assert response.status_code == status, response.text


@pytest.mark.parametrize("who,status", BEARER)
def test_the_query_form_of_sequence_refuses_a_caller_without_access(api_client, outsider, decided, who, status):
    caller = bearer_caller(api_client, outsider, decided, who)

    response = caller.get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}")

    assert response.status_code == status, response.text


# ── bearer routes: sequence edit and the requests for a decision or an edit ──

@pytest.mark.parametrize("who,status", BEARER)
def test_the_sequence_edit_refuses_a_caller_without_access_and_keeps_the_steps(api_client, client, outsider, decided, who, status):
    caller = bearer_caller(api_client, outsider, decided, who)

    response = caller.patch("/api/v1/workflow/sequence", json={"doc_id": decided["doc_id"], "items": [
        {"type": "N", "label": "Look around"}]})

    assert response.status_code == status, response.text
    rows = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"]
    assert [row["type"] for row in rows] == ["T", "TR"]


def test_the_decision_request_refuses_a_signed_in_user_with_no_role_on_the_project(api_client, outsider, root):
    response = api_client(outsider).post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}


def test_the_sequence_edit_request_refuses_a_signed_in_user_with_no_role_on_the_project(api_client, outsider, decided):
    response = api_client(outsider).post("/api/v1/workflow/sequence-edit-request", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}
