"""Q documents: the answer form and answering with an A document (open -> answered)."""
from pathlib import Path

import pytest

from flowgate.account.identity.tokens import service as tokens
from flowgate.workspace.document.repository import documents
from testkit import seed


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def q_document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="Q", status="open", title="Open points")


def answer_documents(flow):
    return [doc for doc in documents.get_documents_by_group_id(flow["group_id"])
            if (doc.get("type_code") or doc.get("type")) == "A"]


def test_form_of_a_q_document(client, q_document, flow):
    response = client.get(f"/api/v1/qa/{q_document['id']}/form")

    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "Q" and body["title"] == "Open points" and body["group_id"] == flow["group_id"]
    assert body["questions"] == []


@pytest.mark.parametrize("text, questions", [
    ("---\ntype: Q\n---\n### Q\nWhich month?\n### A\n\n### Q\nWhich unit?\n", ["Which month?", "Which unit?"]),
    ("---\ntype: Q\n---\nPlease confirm the figures.\n", ["Please confirm the figures."]),
])
def test_form_reads_the_questions_from_the_document_file(client, flow, admin_user, storage_root, text, questions):
    stored = storage_root / "documents" / "open_points.md"
    stored.parent.mkdir(parents=True)
    stored.write_text(text, encoding="utf-8")
    q = seed.documents.create_document(flow, admin_user, type_code="Q", status="open",
                                       file_path="documents/open_points.md")

    response = client.get(f"/api/v1/qa/{q['id']}/form")

    assert response.status_code == 200
    assert response.json()["questions"] == [{"index": index, "text": value}
                                            for index, value in enumerate(questions, 1)]


def test_form_of_a_document_that_is_not_a_q_is_not_found(client, flow, admin_user):
    other = seed.documents.create_document(flow, admin_user, type_code="T")

    assert client.get(f"/api/v1/qa/{other['id']}/form").status_code == 404
    assert client.get("/api/v1/qa/999999/form").status_code == 404


def test_form_refuses_an_anonymous_caller_and_a_bad_id(api_client, client, q_document):
    assert api_client().get(f"/api/v1/qa/{q_document['id']}/form").status_code == 401
    assert client.get("/api/v1/qa/first/form").status_code == 422


def test_form_refuses_a_user_without_project_access(api_client, q_document):
    response = api_client(seed.users.create_user()).get(f"/api/v1/qa/{q_document['id']}/form")

    assert response.status_code == 403


def test_answer_writes_an_a_document_and_moves_the_q_to_answered(client, q_document, flow, admin_user,
                                                               storage_root, clock):
    response = client.post(f"/api/v1/qa/{q_document['doc_id']}/answer",
                           json={"answer_body": "Use the March figures.", "dispatch_mode": "none"})

    assert response.status_code == 200
    body = response.json()
    assert body["raw_token"] is None and body["dispatch_mode"] == "none"
    stored = Path(body["stored_path"])
    assert storage_root in stored.parents
    assert stored.read_text(encoding="utf-8") == "Use the March figures."
    answer = documents.get_by_id(body["a_doc_id"])
    assert answer["triggered_by"] == q_document["doc_id"] and answer["owner_id"] == admin_user["user_id"]
    assert answer["created_at"] == clock.now_iso()
    assert documents.get_by_id(q_document["doc_id"])["status"] == "answered"


def test_answer_with_a_copied_mention_issues_a_follow_up_token(client, q_document):
    response = client.post(f"/api/v1/qa/{q_document['doc_id']}/answer",
                           json={"answer_body": "Approved.", "dispatch_mode": "ment_copy"})

    assert response.status_code == 200
    body = response.json()
    assert body["raw_token"] and body["raw_token"] in body["ment_text"]
    assert tokens.verify(body["raw_token"])["token_id"] == body["token_id"]


def test_answer_refuses_an_outsider_and_an_anonymous_caller(api_client, q_document, flow):
    path = f"/api/v1/qa/{q_document['doc_id']}/answer"
    payload = {"answer_body": "No.", "dispatch_mode": "none"}

    assert api_client().post(path, json=payload).status_code == 401
    assert api_client(seed.users.create_user()).post(path, json=payload).status_code == 403
    assert answer_documents(flow) == []


@pytest.mark.parametrize("payload, status", [
    ({"answer_body": "x"}, 422),
    ({"answer_body": "x", "dispatch_mode": "telepathy"}, 400),
    ({"answer_body": "x", "dispatch_mode": "command"}, 400),
    ({"answer_body": "x", "dispatch_mode": "command", "command_id": "cmd-missing"}, 404),
])
def test_answer_with_an_invalid_dispatch_is_refused(client, q_document, flow, payload, status):
    response = client.post(f"/api/v1/qa/{q_document['doc_id']}/answer", json=payload)

    assert response.status_code == status
    assert answer_documents(flow) == []


def test_answer_with_a_malformed_q_id_is_refused(client):
    response = client.post("/api/v1/qa/not-a-doc-id/answer", json={"answer_body": "x", "dispatch_mode": "none"})

    assert response.status_code == 422


def test_answer_to_a_document_that_is_not_a_q_is_not_found(client, flow, admin_user):
    other = seed.documents.create_document(flow, admin_user, type_code="T", status="open")

    response = client.post(f"/api/v1/qa/{other['doc_id']}/answer", json={"answer_body": "x", "dispatch_mode": "none"})

    assert response.status_code == 404


def test_answer_to_a_closed_q_is_refused(client, flow, admin_user):
    closed = seed.documents.create_document(flow, admin_user, type_code="Q", status="closed")

    response = client.post(f"/api/v1/qa/{closed['doc_id']}/answer", json={"answer_body": "x", "dispatch_mode": "none"})

    assert response.status_code == 409
    assert answer_documents(flow) == []


def test_refused_answer_to_a_draft_q_leaves_no_a_document(client, flow, admin_user, storage_root):
    draft = seed.documents.create_document(flow, admin_user, type_code="Q", status="draft")

    response = client.post(f"/api/v1/qa/{draft['doc_id']}/answer", json={"answer_body": "x", "dispatch_mode": "none"})

    assert response.status_code == 409
    assert answer_documents(flow) == []
