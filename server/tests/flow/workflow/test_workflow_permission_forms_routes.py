"""Permission refusals of the routes that come in two request forms (a path form and a body or query form): each form is called
on its own, because each one reads the caller and the document by its own route. Session routes answer 401 without a login
and 403 without the project grant; bearer routes (decide, advance, head, sequence) answer 401 without a token and 403 to a
worker token of a user who may not read the project. A refused call changes nothing.

A person's login token on a bearer route is held to the person's project role: a user with no role is refused everywhere, a
viewer may read the workflow (head, sequence) but may not decide, advance or edit it, nor hand out a review token. The calls
are made on a Flow no AI run holds and that the Graph does not own, so a refusal can only come from the permission check."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

STEP = {"id": 1, "type": "T", "label": "Build it"}
SESSION = [("anonymous", 401), ("outsider", 403), ("viewer", 403)]
BEARER = [("anonymous", 401), ("outsider-worker", 403), ("outsider", 403), ("viewer", 403)]
BEARER_READ = [("anonymous", 401), ("outsider-worker", 403), ("outsider", 403), ("viewer", 200)]


def session_caller(api_client, outsider, viewer, who):
    return {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]


def bearer_caller(api_client, outsider, viewer, document, who):
    if who == "anonymous":
        return api_client()
    if who == "outsider-worker":
        return api_client(token=seed.tokens.issue_worker_token(document, outsider)["raw_token"])
    return api_client({"outsider": outsider, "viewer": viewer}[who])


def decided_state(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/head").json()


def workflow_state(client, doc):
    """What a write route could change: the head, the sequence rows, the document status and the tokens of the project."""
    stored = flow_workflow.stored_document(doc["doc_id"])
    sequence = client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence")
    return {
        "head": decided_state(client, doc),
        "sequence": sequence.json() if sequence.status_code == 200 else sequence.status_code,
        "status": (stored["status"], stored["doc_review_status"]),
        "tokens": seed.tokens.count_in_project(doc["project_id"]),
    }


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
