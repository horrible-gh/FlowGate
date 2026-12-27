"""Workflow decision and advance routes: ``POST /api/v1/workflow/{doc_id}/decide`` and ``/advance`` with their body forms
``POST /api/v1/workflow/decide`` and ``/advance`` (bearer: a user session or a worker token bound to the document)."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

STEP = {"id": 1, "type": "T", "label": "Build it"}
GARBLED = {"id": 1, "type": "T", "label": "?????????"}


def forced_label_events(doc):
    """The stored records of a corrupted-looking step label that was saved with a reason."""
    from flowgate.flow.workflow.repository import workflow_events

    rows = workflow_events.list_by_project(doc["project_id"])
    return [row for row in rows if "force_encoding_reason_used" in str(row["metadata"])]


# ── decide ──

def test_decide_saves_the_steps_and_adds_each_report_step(client, root):
    response = client.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["doc_id"], body["sequence_count"]) == ("decided", root["doc_id"], 2)
    assert body["head"]["type"] == "T" and body["head"]["label"] == "Build it"


def test_decide_by_body_form_names_the_document_in_the_body(client, root):
    response = client.post("/api/v1/workflow/decide",
                           json={"doc_id": root["doc_id"], "doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 201, response.text
    assert response.json()["doc_id"] == root["doc_id"]


def test_decide_with_a_worker_token_bound_to_the_document_is_accepted(api_client, root, admin_user):
    token = seed.tokens.issue_worker_token(root, admin_user, action_scope="workflow_decide")

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "decided"


def test_decide_twice_is_already_decided(client, decided):
    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "already_decided", "doc_id": decided["doc_id"]}


def test_decide_without_steps_is_invalid_sequence(client, root):
    response = client.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": []})

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "invalid_sequence", "fields": ["sequence"]}


def test_decide_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post(f"/api/v1/workflow/{unknown_doc_id}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_decide_refuses_a_step_label_that_is_corrupted_text(client, root, admin_user):
    response = client.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [GARBLED]})
    refused_events = forced_label_events(root)
    retried = client.post(f"/api/v1/workflow/{root['doc_id']}/decide",
                          json={"doc_class": "R", "sequence": [GARBLED], "force_encoding_reason": "Legacy label kept"})

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "corrupted_label" and refused_events == []
    assert retried.status_code == 201, retried.text
    events = forced_label_events(root)
    assert [row["actor_user_id"] for row in events] == [admin_user["user_id"]]
    assert "Legacy label kept" in str(events[0]["metadata"])


@pytest.mark.parametrize("actor, recorded", [(None, ["u-system"]), ("no-such-user", [])], ids=["unknown", "not-a-user"])
def test_a_forced_step_label_is_saved_whoever_the_record_would_name(store, root, actor, recorded):
    from flowgate.flow.workflow.decision import decide_save

    with store.transaction():
        decide_save.decide_workflow(root["doc_id"], "R", [dict(GARBLED)], force_encoding_reason="Legacy label kept",
                                    actor_user_id=actor)

    from flowgate.flow.workflow.repository import workflow_sequences

    assert workflow_sequences.get_sequence_by_doc_id(root["doc_id"]) is not None
    assert [row["actor_user_id"] for row in forced_label_events(root)] == recorded


def test_decide_without_the_class_is_an_input_error(client, root):
    assert client.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"sequence": [STEP]}).status_code == 422


def test_decide_with_a_token_of_another_scope_is_refused(api_client, root, admin_user):
    token = seed.tokens.issue_worker_token(root, admin_user)

    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "workflow_decision_token_mismatch", "doc_id": root["doc_id"]}


def test_decide_refuses_a_caller_without_a_session(api_client, root):
    response = api_client().post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 401, response.text


# ── advance ──

def test_advance_hands_out_a_token_for_the_head_step(client, decided):
    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["action_scope"], body["worker_document_type"], body["head_item_seq"]) == ("new", "T", 1)
    assert body["token"] and body["mention"] and body["group_id"] == decided["group_id"]


def test_advance_by_body_form_names_the_document_in_the_body(client, decided):
    response = client.post("/api/v1/workflow/advance", json={"doc_id": decided["doc_id"]})

    assert response.status_code == 201, response.text
    assert response.json()["worker_document_type"] == "T"


def test_advance_before_the_decision_is_sequence_not_decided(client, root):
    response = client.post(f"/api/v1/workflow/{root['doc_id']}/advance")

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "sequence_not_decided", "doc_id": root["doc_id"]}


def test_advance_for_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post(f"/api/v1/workflow/{unknown_doc_id}/advance")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_advance_while_the_head_has_a_result_waiting_is_head_in_progress(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    recovered = client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={})

    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert recovered.status_code == 200, recovered.text
    assert response.status_code == 409, response.text
    assert response.json()["error"] == "head_in_progress" and response.json()["head_type"] == "T"


def test_advance_after_every_step_is_approved_is_sequence_exhausted(client, flow, admin_user, decided):
    for type_code, item_seq in (("T", 1), ("TR", 2)):
        step = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="approved")
        recovered = client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={"item_seq": item_seq})
        assert recovered.status_code == 200, recovered.text

    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "sequence_exhausted", "doc_id": decided["doc_id"]}


def test_advance_names_the_selection_it_refuses(client, decided):
    response = client.post(f"/api/v1/workflow/{decided['doc_id']}/advance",
                           json={"continuous": True, "continuation_target_seq": 2,
                                 "continuation_auto_approve_item_seqs": [2]})

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_auto_approve_item_seq"


def test_advance_body_form_needs_the_document_id(client):
    assert client.post("/api/v1/workflow/advance", json={}).status_code == 422


def test_advance_refuses_a_caller_without_a_session(api_client, decided):
    response = api_client().post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == 401, response.text


def test_advance_refuses_a_worker_of_a_user_who_cannot_read_the_project(api_client, outsider, decided):
    token = seed.tokens.issue_worker_token(decided, outsider)

    response = api_client(token=token["raw_token"]).post(f"/api/v1/workflow/{decided['doc_id']}/advance")

    assert response.status_code == 403, response.text
