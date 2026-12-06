"""Workflow head and sequence reads: ``GET /api/v1/workflow/{doc_id}/head``, ``GET /api/v1/workflow/head?doc_id=``,
``GET /api/v1/workflow/{doc_id}/sequence`` and ``GET /api/v1/workflow/sequence?doc_id=`` (bearer: a user session or a worker
token of a user who may read the project)."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

ROW_META = {"note", "source_doc_id", "source_revision_no"}


# ── head ──

def test_head_of_a_document_without_a_decision_is_undecided(client, root):
    response = client.get(f"/api/v1/workflow/{root['doc_id']}/head")

    assert response.status_code == 200, response.text
    assert response.json() == {"doc_id": root["doc_id"], "doc_class": "R", "decided": False, "head": None}


def test_head_of_a_decided_workflow_is_its_first_step(client, decided):
    response = client.get(f"/api/v1/workflow/{decided['doc_id']}/head")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decided"] is True and body["doc_class"] == "R"
    assert (body["head"]["type"], body["head"]["item_seq"], body["head"]["status"]) == ("T", 1, "pending")
    assert body["head"]["next_candidates"] == ["TR"]


def test_head_turns_in_progress_once_a_result_document_fills_the_slot(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={}).status_code == 200

    response = client.get(f"/api/v1/workflow/{decided['doc_id']}/head")

    assert response.json()["head"]["status"] == "in_progress"


def test_head_by_query_form_names_the_document_in_the_query(client, decided):
    response = client.get(f"/api/v1/workflow/head?doc_id={decided['doc_id']}")

    assert response.status_code == 200, response.text
    assert response.json()["head"]["type"] == "T"


def test_head_by_query_form_needs_the_document_id(client):
    assert client.get("/api/v1/workflow/head").status_code == 422


def test_head_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.get(f"/api/v1/workflow/{unknown_doc_id}/head")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_head_refuses_a_caller_without_a_session(api_client, decided):
    response = api_client().get(f"/api/v1/workflow/{decided['doc_id']}/head")

    assert response.status_code == 401, response.text


def test_head_refuses_a_worker_of_a_user_who_cannot_read_the_project(api_client, outsider, decided):
    token = seed.tokens.issue_worker_token(decided, outsider)

    response = api_client(token=token["raw_token"]).get(f"/api/v1/workflow/{decided['doc_id']}/head")

    assert response.status_code == 403, response.text


# ── sequence by path ──

def test_sequence_of_a_document_without_a_decision_is_empty(client, root):
    response = client.get(f"/api/v1/workflow/{root['doc_id']}/sequence")

    assert response.status_code == 200, response.text
    assert response.json() == {"doc_id": root["doc_id"], "doc_class": "R", "decided": False, "sequence": [], "head": None}


def test_sequence_lists_every_step_with_its_result_document(client, decided):
    response = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence")

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["type"] for row in body["sequence"]] == ["T", "TR"]
    assert all({"result_doc_id", "result_seq", "tr_commit"} | ROW_META <= set(row) for row in body["sequence"])
    assert all(row["result_doc_id"] is None and row["status"] == "pending" for row in body["sequence"])
    assert body["head"]["item_seq"] == 1 and body["decided"] is True


def test_sequence_row_shows_the_document_that_filled_its_slot(client, flow, admin_user, decided):
    report = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{report['doc_id']}/workflow/recover", json={}).status_code == 200

    rows = client.get(f"/api/v1/workflow/{decided['doc_id']}/sequence").json()["sequence"]

    assert (rows[0]["result_doc_id"], rows[0]["status"], rows[1]["result_doc_id"]) == (report["doc_id"], "in_progress", None)


def test_sequence_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.get(f"/api/v1/workflow/{unknown_doc_id}/sequence")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_sequence_refuses_a_caller_without_a_session(api_client, decided):
    assert api_client().get(f"/api/v1/workflow/{decided['doc_id']}/sequence").status_code == 401


# ── sequence by query ──

def test_query_sequence_keeps_the_note_and_source_keys_on_every_row(client, flow, admin_user, decided):
    from testkit.seed import flow_workflow_scope

    plan = flow_workflow_scope.create_plan(flow, admin_user)
    saved = client.patch("/api/v1/workflow/sequence", json={"doc_id": decided["doc_id"], "items": [
        {"type": "T", "label": "Keep it", "note": "Keep the saved handoff", "source_doc_id": plan["doc_id"],
         "source_revision_no": 0}]})

    response = client.get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}")

    assert saved.status_code == 200, saved.text
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["doc_class"], body["decided"]) == (decided["doc_id"], "R", True)
    assert body["sequence_id"] and body["note_max_chars"] > 0
    assert len(body["items"]) == 2 and all(ROW_META <= set(row) for row in body["items"])
    assert (body["items"][0]["note"], body["items"][0]["source_doc_id"], body["items"][0]["source_revision_no"]) == (
        "Keep the saved handoff", plan["doc_id"], 0)
    assert (body["items"][1]["note"], body["items"][1]["source_doc_id"], body["items"][1]["source_revision_no"]) == (
        "Keep the saved handoff", plan["doc_id"], 0)   # the report step inherits the handoff of its instruction


def test_query_sequence_of_a_row_without_a_plan_has_empty_provenance(client, decided):
    response = client.get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["has_stale_sources"] is False and body["stale_source_count"] == 0
    assert [(row["type"], row["protected"], row["status"]) for row in body["items"]] == [
        ("T", False, "pending"), ("TR", False, "pending")]


def test_query_sequence_before_the_decision_is_sequence_not_decided(client, root):
    response = client.get(f"/api/v1/workflow/sequence?doc_id={root['doc_id']}")

    assert response.status_code == 400, response.text
    assert response.json() == {"error": "sequence_not_decided", "doc_id": root["doc_id"]}


def test_query_sequence_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.get(f"/api/v1/workflow/sequence?doc_id={unknown_doc_id}")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_query_sequence_needs_the_document_id(client):
    assert client.get("/api/v1/workflow/sequence").status_code == 422


def test_query_sequence_refuses_a_caller_without_a_session(api_client, decided):
    assert api_client().get(f"/api/v1/workflow/sequence?doc_id={decided['doc_id']}").status_code == 401
