"""Reverse time-machine restore (``POST /api/v1/documents/workflow/restore``): the steps a reopen sent back are approved
again, walking forward from the return point the reopen recorded."""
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
def reopened(client, flow, admin_user, decided):
    """The N step of ``decided``, approved and then sent back by a reopen to seq 1 (the return point is recorded)."""
    step = flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="pending_review")
    assert client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={}).status_code == 200
    assert client.post(f"/api/v1/documents/{step['doc_id']}/review_transitions/approve", json={}).status_code == 200
    rewound = client.post("/api/v1/documents/workflow/reopen", json={"doc_id": decided["doc_id"], "target_seq": 1})
    assert rewound.status_code == 200, rewound.text
    return step


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def test_restore_after_a_reopen_approves_the_unchanged_step_again(client, decided, reopened):
    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert reopened["doc_id"] in body["restored"]
    assert flow_workflow.stored_document(reopened["doc_id"])["doc_review_status"] == "approved"


def test_restore_without_a_return_point_restores_nothing(client, decided):
    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["restored"] == []


def test_restore_without_a_document_is_an_input_error(client):
    assert client.post("/api/v1/documents/workflow/restore", json={}).status_code == 422


def test_restore_by_a_user_with_no_role_on_the_project_is_forbidden(outsider_client, decided):
    response = outsider_client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 403, response.text


def test_restore_of_an_unknown_document_is_not_found(client, flow):
    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": f"{flow['group_id']}.9999-R"})

    assert response.status_code == 404, response.text


def test_restore_while_an_ai_run_owns_the_flow_is_locked(client, decided, ai_running):
    ai_running()

    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 423, response.text
    assert response.json()["error"]["code"] == "GROUP_AI_RUN_LOCKED"


def test_restore_of_a_disposed_flow_is_a_conflict(client, flow, decided):
    flow_workflow.dispose(flow)

    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text


def test_restore_of_an_archived_flow_is_a_conflict(client, flow, admin_user, decided):
    from flowgate.workspace.project.repository import groups

    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    response = client.post("/api/v1/documents/workflow/restore", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "flow_archived"
