"""Workflow sequence edit: ``PATCH /api/v1/workflow/sequence`` replaces the pending steps of a decided workflow; started
steps and the report step after them stay (bearer: a user session or a ``workflow_sequence_edit`` worker token)."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow


def edit(client, doc, items, **extra):
    return client.patch("/api/v1/workflow/sequence", json={"doc_id": doc["doc_id"], "items": items, **extra})


def types_of(client, doc):
    return [row["type"] for row in client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence").json()["sequence"]]


def test_edit_replaces_the_pending_steps_and_adds_their_report_steps(client, decided):
    response = client.patch("/api/v1/workflow/sequence", json={
        "doc_id": decided["doc_id"], "items": [{"type": "N", "label": "Look around"}, {"type": "T", "label": "Build"}]})

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "updated", "doc_id": decided["doc_id"], "pending_count": 4, "protected_count": 0}
    assert types_of(client, decided) == ["N", "NR", "T", "TR"]


def test_edit_keeps_the_step_that_already_has_a_result_document(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={}).status_code == 200

    response = edit(client, decided, [{"type": "N", "label": "Look around"}])

    assert response.status_code == 200, response.text
    assert response.json()["protected_count"] == 2 and response.json()["pending_count"] == 2
    assert types_of(client, decided) == ["T", "TR", "N", "NR"]


def test_edit_before_the_decision_is_sequence_not_decided(client, root):
    response = edit(client, root, [{"type": "T", "label": "Build"}])

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "sequence_not_decided", "doc_id": root["doc_id"]}


def test_edit_with_no_step_left_is_invalid_sequence_empty(client, decided):
    response = edit(client, decided, [])

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "invalid_sequence_empty", "doc_id": decided["doc_id"]}
    assert types_of(client, decided) == ["T", "TR"]


def test_edit_names_the_row_whose_source_revision_has_no_document(client, decided):
    response = edit(client, decided, [{"type": "T", "label": "Build", "source_revision_no": 3}])

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_sequence_item" and response.json()["item_index"] == 0


def test_edit_refuses_a_note_longer_than_the_limit(client, decided):
    response = edit(client, decided, [{"type": "T", "label": "Build", "note": "x" * 5000}])

    assert response.status_code == 422, response.text
    body = response.json()
    assert (body["error"], body["item_index"], body["length"] > body["max"]) == ("note_too_long", 0, True)


def test_edit_refuses_a_step_label_that_is_corrupted_text(client, decided):
    response = edit(client, decided, [{"type": "T", "label": "?????????"}])

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "corrupted_label"


def test_edit_that_keeps_a_corrupted_label_records_the_reason_under_the_editor(client, decided, admin_user):
    from flowgate.flow.workflow.repository import workflow_events

    response = edit(client, decided, [{"type": "T", "label": "?????????"}], force_encoding_reason="Legacy label kept")

    assert response.status_code == 200, response.text
    recorded = [row["actor_user_id"] for row in workflow_events.list_by_project(decided["project_id"])
                if "force_encoding_reason_used" in str(row["metadata"])]
    assert recorded == [admin_user["user_id"]]


def test_edit_of_a_sequence_that_changed_since_it_was_read_is_sequence_changed(client, decided):
    response = edit(client, decided, [{"type": "N", "label": "Look around"}], expected_workflow_tag="stale-tag")

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["error"] == "sequence_changed" and body["expected_workflow_tag"] == "stale-tag"
    assert types_of(client, decided) == ["T", "TR"]


def test_edit_without_items_is_an_input_error(client, decided):
    assert client.patch("/api/v1/workflow/sequence", json={"doc_id": decided["doc_id"]}).status_code == 422


def test_edit_with_a_token_of_another_scope_is_refused(api_client, decided, admin_user):
    token = seed.tokens.issue_worker_token(decided, admin_user)

    response = edit(api_client(token=token["raw_token"]), decided, [{"type": "T", "label": "Build"}])

    assert response.status_code == 403, response.text
    assert response.json() == {"error": "workflow_sequence_edit_token_mismatch", "doc_id": decided["doc_id"]}


def test_edit_with_the_edit_token_of_the_document_is_accepted(api_client, decided, admin_user):
    token = seed.tokens.issue_worker_token(decided, admin_user, action_scope="workflow_sequence_edit")

    response = edit(api_client(token=token["raw_token"]), decided, [{"type": "N", "label": "Look around"}])

    assert response.status_code == 200, response.text


def test_edit_refuses_a_caller_without_a_session(api_client, decided):
    response = edit(api_client(), decided, [{"type": "T", "label": "Build"}])

    assert response.status_code == 401, response.text
