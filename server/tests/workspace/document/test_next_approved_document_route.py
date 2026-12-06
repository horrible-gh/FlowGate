"""Creating an approved document of a workflow in one step (``POST /api/v1/documents/next-approved``). Only an
administrator may approve, so the server answers a member 403 after the checks on the target. The body carries no title
or content: the server writes them."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow



@pytest.fixture
def root(flow, admin_user, storage_root):
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")


@pytest.fixture
def decided(client, root):
    """The root with a decided workflow of one step N; the head is the N slot."""
    response = flow_workflow.decide(client, root, ("N",))
    assert response.status_code == 201, response.text
    return root


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def body(flow, prev, **changes):
    request = {"project_id": flow["project_id"], "group_id": flow["group_id"],
               "prev_doc_id": prev["doc_id"], "type_code": "N"}
    request.update(changes)
    return request


def test_next_approved_creates_the_head_slot_as_an_approved_document(client, flow, decided):
    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided))

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["doc_id"].startswith(f"{flow['group_id']}.")
    assert created["data"]["doc_review_status"] == "approved"
    assert "content_source" in created


def test_next_approved_for_a_type_outside_the_auto_approved_set_is_refused(client, flow, decided):
    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided, type_code="AC"))

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Auto-approved document not allowed for type: AC"


def test_next_approved_for_another_type_than_the_head_is_a_conflict(client, flow, decided):
    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided, type_code="T"))

    assert response.status_code == 409, response.text


def test_next_approved_after_an_unknown_previous_document_is_not_found(client, flow, decided):
    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided, prev_doc_id=f"{flow['group_id']}.9999-R"))

    assert response.status_code == 404, response.text


def test_next_approved_into_another_flow_than_the_previous_document_s_is_forbidden(client, flow, admin_user, decided):
    other = seed.flows.create_flow(seed.projects.create_project(admin_user))

    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided, group_id=other["group_id"]))

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Project/resource mismatch"


def test_next_approved_while_an_ai_run_owns_the_flow_is_locked(client, flow, decided, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/next-approved", json=body(flow, decided))

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_next_approved_without_a_session_is_unauthorized(api_client, flow, decided):
    assert api_client().post("/api/v1/documents/next-approved", json=body(flow, decided)).status_code == 401


def test_next_approved_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, flow, decided):
    assert outsider_client.post("/api/v1/documents/next-approved", json=body(flow, decided)).status_code == 403


def test_next_approved_by_a_member_is_refused_for_lack_of_the_approval_permission(api_client, flow, decided):
    member = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_developer"}])

    response = api_client(member).post("/api/v1/documents/next-approved", json=body(flow, decided))

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "document.approve permission is required."
