"""Creating the next empty document of a workflow (``POST /api/v1/documents/next-empty``) and its preflight
(``GET /api/v1/documents/next-empty/preflight``). The workflow is decided on a requirement root first."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow



@pytest.fixture
def root(flow, admin_user, storage_root):
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")


@pytest.fixture
def decided(client, root):
    """The root with a decided workflow of one step N (and its report step NR); the head is the N slot."""
    response = flow_workflow.decide(client, root, ("N",))
    assert response.status_code == 201, response.text
    return root


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def body(flow, prev, **changes):
    """A valid create request for the head of the workflow of ``prev``, with ``changes`` applied."""
    request = {"project_id": flow["project_id"], "group_id": flow["group_id"], "prev_doc_id": prev["doc_id"],
               "type_code": "N", "title": "Next note"}
    request.update(changes)
    return request


def test_next_empty_creates_the_head_slot_as_a_pending_review_document(client, flow, decided):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided))

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["doc_id"].startswith(f"{flow['group_id']}.")
    assert created["data"]["type_code"] == "N"
    assert created["data"]["doc_review_status"] == "pending_review"
    assert created["stored_path"]


def test_next_empty_for_a_slot_that_is_already_filled_is_a_conflict(client, flow, decided):
    assert client.post("/api/v1/documents/next-empty", json=body(flow, decided)).status_code == 201

    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided))

    assert response.status_code == 409, response.text


@pytest.mark.parametrize("changes,status,detail", [
    ({"title": "   "}, 422, "Title is required."),
    ({"title": "x" * 101}, 422, "Title must be 100 characters or fewer."),
    ({"type_code": "AC"}, 422, "Cannot create an empty document for type: AC"),
    ({"type_code": "WP"}, 410, None),
])
def test_next_empty_refuses_a_bad_title_or_a_type_without_an_empty_document(client, flow, decided, changes, status, detail):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, **changes))

    assert response.status_code == status, response.text
    if detail is not None:
        assert response.json()["detail"] == detail


def test_next_empty_for_a_server_assembled_type_is_an_input_error(client, flow, decided):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, type_code="TSR"))

    assert response.status_code == 422, response.text


def test_next_empty_after_an_unknown_previous_document_is_not_found(client, flow, decided):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, prev_doc_id=f"{flow['group_id']}.9999-R"))

    assert response.status_code == 404, response.text


def test_next_empty_into_another_project_than_the_previous_document_s_is_forbidden(client, flow, admin_user, decided):
    other = seed.projects.create_project(admin_user)

    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, project_id=other["project_id"]))

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Project/resource mismatch"


def test_next_empty_into_another_flow_than_the_previous_document_s_is_forbidden(client, flow, admin_user, decided):
    other = seed.flows.create_flow(seed.projects.create_project(admin_user))

    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, group_id=other["group_id"]))

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Project/resource mismatch"


def test_next_empty_for_another_type_than_the_head_is_a_conflict(client, flow, decided):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided, type_code="T"))

    assert response.status_code == 409, response.text


def test_next_empty_after_a_document_without_a_workflow_is_refused(client, flow, document):
    response = client.post("/api/v1/documents/next-empty", json=body(flow, document))

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Workflow is not defined."


def test_next_empty_while_an_ai_run_owns_the_flow_is_locked(client, flow, decided, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/next-empty", json=body(flow, decided))

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_next_empty_without_a_session_is_unauthorized(api_client, flow, decided):
    assert api_client().post("/api/v1/documents/next-empty", json=body(flow, decided)).status_code == 401


def test_next_empty_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, flow, decided):
    assert outsider_client.post("/api/v1/documents/next-empty", json=body(flow, decided)).status_code == 403


def test_preflight_for_an_ordinary_type_answers_ok(client, decided):
    response = client.get("/api/v1/documents/next-empty/preflight", params={"prev_doc_id": decided["doc_id"], "type_code": "N"})

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}


def test_preflight_without_its_query_parameters_is_an_input_error(client, decided):
    response = client.get("/api/v1/documents/next-empty/preflight", params={"prev_doc_id": decided["doc_id"]})

    assert response.status_code == 422, response.text


def test_preflight_for_a_document_the_caller_cannot_write_is_forbidden(outsider_client, decided):
    response = outsider_client.get("/api/v1/documents/next-empty/preflight", params={"prev_doc_id": decided["doc_id"], "type_code": "N"})

    assert response.status_code == 403, response.text


def test_preflight_for_tr2_after_an_unknown_previous_document_is_not_found(client, flow):
    response = client.get("/api/v1/documents/next-empty/preflight", params={"prev_doc_id": f"{flow['group_id']}.9999-R", "type_code": "TR2"})

    assert response.status_code == 404, response.text
