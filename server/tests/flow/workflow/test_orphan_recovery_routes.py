"""Orphan recovery: ``POST /api/v1/documents/{doc_id}/workflow/recover`` attaches a workflow document that no step holds to
the empty step it fits (the current head unless ``item_seq`` names one). It needs document.approve."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow, flow_workflow_locks


def slot(client, root, seq=0):
    return client.get(f"/api/v1/workflow/{root['doc_id']}/sequence").json()["sequence"][seq]


def test_recovery_attaches_the_document_to_the_head_step(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["recovered"], body["item_seq"], body["document"]["doc_id"]) == (True, 1, report["doc_id"])
    assert slot(client, decided)["result_doc_id"] == report["doc_id"]


def test_recovery_attaches_the_document_to_the_step_it_names(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="TR")

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={"item_seq": 2})

    assert response.status_code == 200, response.text
    assert response.json()["item_seq"] == 2 and slot(client, decided, 1)["result_doc_id"] == report["doc_id"]


def test_recovery_of_a_document_a_step_already_holds_is_not_orphaned(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={}).status_code == 200

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert "not_orphaned" in response.text


def test_recovery_into_a_step_another_document_holds_is_slot_occupied(client, flow, admin_user, decided):
    holder = flow_workflow.filed_document(flow, admin_user, type_code="T")
    later = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{holder['doc_id']}/workflow/recover", json={}).status_code == 200

    response = client.post(f"/api/v1/documents/{later['doc_id']}/workflow/recover", json={"item_seq": 1})

    assert response.status_code == 409, response.text
    assert "slot_occupied" in response.text and holder["doc_id"] in response.text
    assert slot(client, decided)["result_doc_id"] == holder["doc_id"]


def test_recovery_in_a_flow_without_a_decision_is_not_orphaned(client, flow, admin_user, root):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert "not_orphaned" in response.text


def test_recovery_of_a_conversation_document_is_refused(client, flow, admin_user, decided):
    question = seed.documents.create_document(flow, admin_user, type_code="Q")

    response = client.post(f"/api/v1/documents/{question['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert "slot_type_not_recoverable" in response.text


def test_recovery_into_a_step_of_another_type_is_refused(client, flow, admin_user, decided):
    note = flow_workflow.filed_document(flow, admin_user, type_code="N")

    response = client.post(f"/api/v1/documents/{note['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert "slot_type_mismatch" in response.text


def test_recovery_into_a_step_that_does_not_exist_is_refused(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={"item_seq": 99})

    assert response.status_code == 409, response.text
    assert "no_available_slot" in response.text


def test_recovery_of_a_document_without_a_stored_file_is_refused(client, flow, admin_user, decided):
    report = seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert "no_file_path" in response.text


def test_recovery_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post(f"/api/v1/documents/{unknown_doc_id}/workflow/recover", json={})

    assert response.status_code == 404, response.text


def test_recovery_with_a_step_number_that_is_not_a_number_is_an_input_error(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")

    assert client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={"item_seq": "first"}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_recovery_refuses_who_may_not_approve(api_client, outsider, viewer, flow, admin_user, decided, who, status):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == status


# ── an AI run holds the Flow ──

def test_recovery_is_refused_while_an_ai_run_holds_the_flow_and_attaches_nothing(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    lease = flow_workflow_locks.hold_flow(flow)

    response = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert response.status_code == 423, response.text
    error = response.json()["error"]
    assert (error["code"], error["run_id"], error["run_live"]) == ("GROUP_AI_RUN_LOCKED", lease["run_id"], False)
    assert slot(client, decided)["result_doc_id"] is None


def test_recovery_attaches_the_document_once_the_ai_run_has_let_the_flow_go(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    flow_workflow_locks.hold_flow(flow)
    refused = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    retried = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    assert (refused.status_code, released.status_code, retried.status_code) == (423, 200, 200)
    assert retried.json()["recovered"] is True and slot(client, decided)["result_doc_id"] == report["doc_id"]
