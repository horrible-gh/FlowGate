"""Final approval of a workflow (``POST /api/v1/documents/workflow/final-approval``): once every step of the root's
workflow is realized and approved, the approval-gate document (AC) is created for the root."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow



@pytest.fixture
def root(flow, admin_user, storage_root):
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")


@pytest.fixture
def decided(client, root):
    """The root with a decided workflow of one step N (and its report step NR)."""
    response = flow_workflow.decide(client, root, ("N",))
    assert response.status_code == 201, response.text
    return root


@pytest.fixture
def finished(client, flow, admin_user, decided):
    """``decided`` with both of its steps filled and approved; the head is now the final approval."""
    for type_code in ("N", "NR"):
        step = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="pending_review")
        assert client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={}).status_code == 200
        approved = client.post(f"/api/v1/documents/{step['doc_id']}/review_transitions/approve", json={})
        assert approved.status_code == 200, approved.text
    return decided


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def test_final_approval_before_the_last_step_is_a_conflict(client, decided):
    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Final approval is not the current step"


def test_final_approval_after_every_step_creates_the_ac_document(client, finished):
    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": finished["doc_id"]})

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["doc_id"].startswith(f"{finished['group_id']}.")
    assert created["data"]["type_code"] == "AC"
    assert created["data"]["title"] == "Final Approval"


def test_final_approval_again_returns_the_same_unapproved_ac(client, finished):
    first = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": finished["doc_id"]})
    again = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": finished["doc_id"]})

    assert first.status_code == 201, first.text
    assert again.status_code == 201, again.text
    assert again.json()["doc_id"] == first.json()["doc_id"]


def test_final_approval_without_a_document_is_an_input_error(client):
    assert client.post("/api/v1/documents/workflow/final-approval", json={}).status_code == 422


def test_final_approval_of_an_unknown_document_is_not_found(client, flow):
    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": f"{flow['group_id']}.9999-R"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Resource not found"


def test_final_approval_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, finished):
    response = outsider_client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": finished["doc_id"]})

    assert response.status_code == 403, response.text


def test_final_approval_while_an_ai_run_owns_the_flow_is_locked(client, finished, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": finished["doc_id"]})

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_final_approval_of_a_disposed_flow_is_a_conflict(client, flow, decided):
    flow_workflow.dispose(flow)

    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text


def test_final_approval_of_an_archived_flow_is_a_conflict(client, flow, admin_user, decided):
    from flowgate.workspace.project.repository import groups

    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "flow_archived"
