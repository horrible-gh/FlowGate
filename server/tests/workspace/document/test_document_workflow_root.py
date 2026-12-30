"""Workflow root actions on a document: steps, R <-> B conversion, the return point and its commit retries."""
import pytest

from testkit import seed
from testkit.seed import flow_card, flow_graph, flow_workflow


@pytest.fixture
def root(flow, admin_user):
    """The Flow's requirement root (an ``R`` document) before any workflow decision."""
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def test_workflow_steps_are_saved_on_a_root(client, root):
    response = client.patch(f"/api/v1/documents/{root['doc_id']}/workflow", json={"workflow_steps": ["T", "TR"]})

    assert response.status_code == 200, response.json()
    assert response.json()["workflow_steps"] == ["T", "TR"]


def test_workflow_steps_are_only_for_a_root(client, document):
    response = client.patch(f"/api/v1/documents/{document['doc_id']}/workflow", json={"workflow_steps": ["T"]})

    assert response.status_code == 400


def test_workflow_steps_need_update_access(outsider_client, root):
    response = outsider_client.patch(f"/api/v1/documents/{root['doc_id']}/workflow", json={"workflow_steps": ["T"]})

    assert response.status_code == 403


def test_malformed_workflow_steps_are_an_input_error(client, root):
    response = client.patch(f"/api/v1/documents/{root['doc_id']}/workflow", json={"workflow_steps": "T,TR"})

    assert response.status_code == 422


def test_workflow_steps_of_a_root_are_locked_while_an_ai_run_owns_the_flow(client, root, ai_running):
    ai_running()

    response = client.patch(f"/api/v1/documents/{root['doc_id']}/workflow", json={"workflow_steps": ["T"]})

    assert response.status_code == 423


def test_workflow_steps_rpc_saves_by_the_doc_id_in_the_body(client, root):
    response = client.patch("/api/v1/documents/workflow", json={"doc_id": root["doc_id"], "workflow_steps": ["T"]})

    assert response.status_code == 200 and response.json()["workflow_steps"] == ["T"]


def test_workflow_steps_rpc_needs_update_access(outsider_client, root):
    response = outsider_client.patch("/api/v1/documents/workflow", json={"doc_id": root["doc_id"], "workflow_steps": []})

    assert response.status_code == 403


def test_workflow_steps_rpc_without_a_document_is_an_input_error(client):
    assert client.patch("/api/v1/documents/workflow", json={"workflow_steps": ["T"]}).status_code == 422


def test_workflow_steps_rpc_of_an_unknown_document_is_not_found(client):
    response = client.patch("/api/v1/documents/workflow", json={"doc_id": "nope.none.0001.0001-R", "workflow_steps": []})

    assert response.status_code == 404


def test_a_pristine_root_converts_from_r_to_b(client, root):
    response = client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": "B"})

    assert response.status_code == 200, response.json()
    assert root["doc_id"][:-2] + "-B" in str(response.json())
    assert response.json()["data"]["type_code"] == "B"


def test_the_root_of_a_graph_owned_flow_converts_by_succession(client, flow, admin_user, storage_root):
    old = flow_card.standalone_document(flow, admin_user, title="Requirement", type_code="R")["doc_id"]
    flow_graph.linear(flow, admin_user)

    response = client.patch(f"/api/v1/documents/{old}/root-type", json={"new_type": "B"})

    assert response.status_code == 200, response.json()
    new = response.json()["data"]
    assert new["type_code"] == "B" and response.json()["conversion"]["mode"] == "succession"
    assert flow_card.document(old)["superseded_by"] == new["doc_id"]


@pytest.fixture(params=[False, True], ids=["root-alone", "with-a-child"])
def asked_root(request, flow, admin_user, storage_root):
    """``{"doc_id", "item_id"}``: a filed root of an unassigned Flow with an unanswered question, alone or with a
    document that points at it (its conversion then keeps the old root as history)."""
    root = flow_workflow.filed_document(flow, admin_user, type_code="R")
    if request.param:
        flow_workflow.filed_document(flow, admin_user, type_code="M", target_id=root["doc_id"])
    return {"doc_id": root["doc_id"], "item_id": flow_card.question(root["doc_id"], admin_user)}


def conversion_refusal(client, doc_id):
    """The refusal code the document read tells before anybody asks for the change."""
    read = client.get(f"/api/v1/documents/{doc_id}", params={"include": "root_conversion"}).json()
    return (read["root_conversion"]["refusal"] or {}).get("code")


def test_an_unanswered_question_on_the_root_refuses_the_conversion_and_is_told_before(client, asked_root):
    doc_id = asked_root["doc_id"]
    before = flow_card.document(doc_id)

    told = conversion_refusal(client, doc_id)
    response = client.patch(f"/api/v1/documents/{doc_id}/root-type", json={"new_type": "B"})

    assert told == "flow_question_open"
    assert (response.status_code, response.json()["error"]) == (409, "flow_question_open"), response.text
    assert flow_card.document(doc_id) == before


def test_the_root_converts_once_its_question_is_answered(client, asked_root):
    doc_id = asked_root["doc_id"]
    answered = client.post(f"/api/v1/q/{doc_id}/items/{asked_root['item_id']}/answers", json={"body": "Port 9090."})
    assert answered.status_code in (200, 201), answered.text

    told = conversion_refusal(client, doc_id)
    response = client.patch(f"/api/v1/documents/{doc_id}/root-type", json={"new_type": "B"})

    assert told is None
    assert response.status_code == 200, response.text
    assert response.json()["data"]["type_code"] == "B"


def test_a_question_on_another_document_does_not_refuse_the_conversion(client, flow, admin_user, root):
    other = seed.documents.create_document(flow, admin_user)
    flow_card.question(other["doc_id"], admin_user)

    response = client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": "B"})

    assert response.status_code == 200, response.text


def test_converting_a_document_that_is_not_a_root_is_refused(client, document):
    response = client.patch(f"/api/v1/documents/{document['doc_id']}/root-type", json={"new_type": "B"})

    assert response.status_code == 422, response.json()


def test_converting_to_an_unknown_root_type_is_an_input_error(client, root):
    assert client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": "T"}).status_code == 422


def test_converting_a_root_needs_update_access(outsider_client, root):
    response = outsider_client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": "B"})

    assert response.status_code == 403


def test_converting_an_unknown_document_is_not_found(client):
    response = client.patch("/api/v1/documents/nope.none.0001.0001-R/root-type", json={"new_type": "B"})

    assert response.status_code == 404


def test_the_return_point_of_a_flow_is_read_through_one_of_its_documents(client, root):
    response = client.get(f"/api/v1/documents/workflow/{root['doc_id']}/return-point")

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True and "return_point" in response.json()


def test_the_return_point_needs_read_access(outsider_client, root):
    assert outsider_client.get(f"/api/v1/documents/workflow/{root['doc_id']}/return-point").status_code == 403


def test_the_return_point_of_an_unknown_document_is_not_found(client):
    assert client.get("/api/v1/documents/workflow/nope.none.0001.0001-R/return-point").status_code == 404


def test_retrying_the_commit_cancel_answers_what_was_attempted(client, root):
    response = client.post(f"/api/v1/documents/workflow/{root['doc_id']}/return-point/cancel-commits")

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True and "tr_commit_cancel" in response.json()


def test_retrying_the_commit_cancel_needs_update_access(outsider_client, root):
    response = outsider_client.post(f"/api/v1/documents/workflow/{root['doc_id']}/return-point/cancel-commits")

    assert response.status_code == 403


def test_retrying_the_commit_cancel_is_locked_while_an_ai_run_owns_the_flow(client, root, ai_running):
    ai_running()

    response = client.post(f"/api/v1/documents/workflow/{root['doc_id']}/return-point/cancel-commits")

    assert response.status_code == 423


def test_retrying_the_commit_cancel_of_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/workflow/nope.none.0001.0001-R/return-point/cancel-commits")

    assert response.status_code == 404


def test_retrying_the_commit_reapply_answers_what_was_restored(client, root):
    response = client.post(f"/api/v1/documents/workflow/{root['doc_id']}/return-point/reapply-commits")

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True and "tr_commit_restore" in response.json()


def test_retrying_the_commit_reapply_needs_update_access(outsider_client, root):
    response = outsider_client.post(f"/api/v1/documents/workflow/{root['doc_id']}/return-point/reapply-commits")

    assert response.status_code == 403


def test_retrying_the_commit_reapply_of_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/workflow/nope.none.0001.0001-R/return-point/reapply-commits")

    assert response.status_code == 404
