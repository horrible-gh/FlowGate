"""/api/v2/chat/...: a CLI chat run reads and edits documents with its chat token, on behalf of its user.

Card lines: GET /chat/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document and POST .../revisions.
By id: GET /chat/documents/{doc_id}, POST /chat/documents/{doc_id}/revisions, POST /chat/documents (create).
"""
import pytest

from testkit import seed
from testkit.fakes.flow_card import (  # noqa: F401  (fixtures)
    card_flow, card_project, chat_runs, chat_session, no_document_create, outsider, root_create, viewer,
)
from testkit.seed import flow_card


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


def _slot_path(flow, node_key, slot="instruction"):
    return f"/api/v2/chat/flows/{flow['group_id']}/nodes/{node_key}/slots/{slot}/document"


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.custom_card(card_flow, admin_user)


@pytest.fixture
def instruction(card_flow, card):
    return flow_card.line_document(card_flow, card, "instruction")


def _edit(doc, content="Chat wrote this.\n", key="chat-1"):
    return {"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"], "content": content,
            "idempotency_key": key}


def test_chat_reads_a_card_line_document(api_client, card_flow, card, instruction, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).get(
        f"/api/v2/chat/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/instruction/document")

    assert response.status_code == 200, response.text
    assert (response.json()["doc_id"], response.json()["line"]["slot"]) == (instruction["doc_id"], "instruction")


def test_chat_in_edit_mode_revises_a_card_line_document(api_client, card_flow, card, instruction, chat_session):
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/instruction/document/revisions",
                                                  json=_edit(instruction))

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 1
    assert "Chat wrote this." in flow_card.body_text(instruction["doc_id"])


def test_a_chat_that_writes_an_instruction_is_told_no_instruction_ai_is_used(api_client, card_flow, card, instruction,
                                                                             chat_session):
    client = api_client(token=chat_session("edit")["raw"])
    by_line = _slot_path(card_flow, card["node_key"]) + "/revisions"
    by_id = f"/api/v2/chat/documents/{instruction['doc_id']}/revisions"

    blank = client.post(by_line, json=_edit(instruction, "\n", "chat-1"))
    line = client.post(by_line, json={**_edit(instruction, key="chat-2"), "expected_revision": 1})
    document = client.post(by_id, json={"expected_revision": 2, "content": "Again.\n", "idempotency_key": "chat-3"})

    assert "facts" not in blank.json(), blank.text
    for saved in (line, document):
        assert saved.status_code == 200, saved.text
        assert len(saved.json()["facts"]) == 1 and "uses no instruction AI" in saved.json()["facts"][0]


def test_chat_in_reading_mode_cannot_revise(api_client, card_flow, card, instruction, chat_session):
    chat = chat_session("read_only")

    response = api_client(token=chat["raw"]).post(_slot_path(card_flow, card["node_key"]) + "/revisions",
                                                  json=_edit(instruction))

    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "chat_document_edit_mode_denied"
    assert (error["params"]["effective_kind"], error["params"]["required_kind"]) == ("read", "read_write")
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("bearer, detail", [(None, "Not authenticated"), ("not-a-token", "Token is invalid")])
def test_chat_route_without_a_valid_token_is_unauthorized(api_client, card_flow, card, bearer, detail):
    response = api_client(token=bearer).get(_slot_path(card_flow, card["node_key"]))

    assert response.status_code == 401
    assert _code(response) == detail, response.text


def test_worker_edit_token_is_not_a_chat_token(api_client, card_flow, card, instruction, admin_user):
    token = seed.tokens.issue_worker_token(instruction, admin_user)

    response = api_client(token=token["raw_token"]).get(_slot_path(card_flow, card["node_key"]))

    assert response.status_code == 403
    assert response.json()["error"] == {"code": "chat_document_forbidden", "message": response.json()["error"]["message"],
                                        "params": {}}


def test_chat_token_of_a_finished_run_is_refused(api_client, card_flow, card, chat_session, chat_runs):
    chat = chat_session()
    chat_runs.finish(chat["run"]["run_id"])

    response = api_client(token=chat["raw"]).get(_slot_path(card_flow, card["node_key"]))

    assert response.status_code == 409
    assert _code(response) == "chat_document_run_finished", response.text


def test_chat_token_of_a_cancelling_run_is_refused(api_client, card_flow, card, chat_session):
    chat = chat_session()
    chat["run"]["status"] = "cancelling"

    response = api_client(token=chat["raw"]).get(_slot_path(card_flow, card["node_key"]))

    assert response.status_code == 409
    assert _code(response) == "chat_document_run_cancelled", response.text


def test_chat_line_revision_with_a_broken_body_is_refused(api_client, card_flow, card, chat_session):
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(_slot_path(card_flow, card["node_key"]) + "/revisions",
                                                  content=b"{", headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert _code(response) == "invalid_request", response.text


def test_chat_line_revision_with_a_stale_revision_is_a_conflict(api_client, card_flow, card, instruction, chat_session):
    chat = chat_session("edit")
    path = _slot_path(card_flow, card["node_key"]) + "/revisions"
    api_client(token=chat["raw"]).post(path, json=_edit(instruction))

    response = api_client(token=chat["raw"]).post(path, json=_edit(instruction, "Late.\n", "chat-2"))

    assert response.status_code == 409
    assert _code(response) == "revision_conflict", response.text


# ── by doc_id ────────────────────────────────────────────────────────────────

def test_chat_reads_a_document_by_id(api_client, card_flow, card, instruction, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).get(f"/api/v2/chat/documents/{instruction['doc_id']}")

    assert response.status_code == 200, response.text
    assert (response.json()["doc_id"], response.json()["edit_path"]) == (instruction["doc_id"], "card")


def test_chat_read_of_an_unknown_document_is_not_found(api_client, chat_session):
    chat = chat_session()

    response = api_client(token=chat["raw"]).get("/api/v2/chat/documents/no.such.0001-R")

    assert response.status_code == 404
    assert _code(response) == "Resource not found", response.text


def test_chat_revises_a_standalone_document_by_id(api_client, card_flow, admin_user, chat_session):
    doc = flow_card.standalone_document(card_flow, admin_user)
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/documents/{doc['doc_id']}/revisions",
        json={"expected_revision": doc["revision_no"], "content": "Chat body.\n", "idempotency_key": "chat-doc-1"})

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == doc["revision_no"] + 1
    assert "Chat body." in flow_card.body_text(doc["doc_id"])


@pytest.mark.parametrize("payload, code", [
    ({"content": "x", "idempotency_key": "k1"}, "expected_revision_missing"),
    ({"expected_revision": 0, "content": "x", "idempotency_key": "k1", "actor": "me"}, "invalid_request"),
])
def test_chat_revision_by_id_with_a_malformed_body_is_refused(api_client, card_flow, admin_user, chat_session,
                                                             payload, code):
    doc = flow_card.standalone_document(card_flow, admin_user)
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(f"/api/v2/chat/documents/{doc['doc_id']}/revisions", json=payload)

    assert response.status_code == 422
    assert _code(response) == code, response.text


def test_chat_revision_by_id_in_reading_mode_is_denied(api_client, card_flow, admin_user, chat_session):
    doc = flow_card.standalone_document(card_flow, admin_user)
    chat = chat_session("read_only")

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/documents/{doc['doc_id']}/revisions",
        json={"expected_revision": doc["revision_no"], "content": "x\n", "idempotency_key": "k1"})

    assert response.status_code == 403
    assert _code(response) == "chat_document_edit_mode_denied", response.text


def test_chat_creates_a_requirement_once_per_key(api_client, chat_session):
    chat = chat_session("edit")
    request = {"title": "Chat requirement", "content": "What we need.\n", "idempotency_key": "create-1"}

    first = api_client(token=chat["raw"]).post("/api/v2/chat/documents", json=request)
    again = api_client(token=chat["raw"]).post("/api/v2/chat/documents", json=request)

    assert first.status_code == 200, first.text
    created = flow_card.document(first.json()["doc_id"])
    assert created["type_code"] == "R"
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["doc_id"] == first.json()["doc_id"]


@pytest.mark.parametrize("payload, code", [
    ({"doc_type": "T", "title": "x", "idempotency_key": "c1"}, "invalid_request"),
    ({"title": "x", "content": "---\nproject: p\n---\nbody", "idempotency_key": "c1"}, "invalid_content"),
    ({"content": "body", "idempotency_key": "c1"}, "invalid_request"),
    ({"title": "x", "content": "body"}, "invalid_request"),
])
def test_chat_create_with_a_malformed_body_is_refused(api_client, chat_session, payload, code):
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post("/api/v2/chat/documents", json=payload)

    assert response.status_code == 422
    assert _code(response) == code, response.text


def test_chat_create_in_reading_mode_is_denied(api_client, chat_session):
    chat = chat_session("read_only")

    response = api_client(token=chat["raw"]).post("/api/v2/chat/documents",
                                                  json={"title": "x", "content": "y", "idempotency_key": "c1"})

    assert response.status_code == 403
    assert _code(response) == "chat_document_edit_mode_denied", response.text


def test_chat_create_in_edit_mode_without_create_permission_is_denied(api_client, chat_session, admin_user,
                                                                      no_document_create):
    chat = chat_session("edit")
    no_document_create(admin_user)

    response = api_client(token=chat["raw"]).post("/api/v2/chat/documents",
                                                  json={"title": "x", "content": "y", "idempotency_key": "c1"})

    assert response.status_code == 403, response.text
    error = response.json()["error"]
    assert (error["code"], error["params"]) == ("permission_denied", {"required": "project.document.create"})


def test_chat_create_refused_by_the_create_service_is_rejected(api_client, chat_session, root_create):
    chat = chat_session("edit")
    root_create.refuse("module is closed")
    request = {"title": "x", "content": "y", "idempotency_key": "c1"}

    response = api_client(token=chat["raw"]).post("/api/v2/chat/documents", json=request)

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert (error["code"], error["params"]) == ("document_create_rejected", {"errors": [{"message": "module is closed"}]})
    root_create.restore()
    retried = api_client(token=chat["raw"]).post("/api/v2/chat/documents", json=request)
    assert retried.status_code == 200 and retried.json()["replayed"] is False, retried.text


@pytest.mark.parametrize("method, path", [
    ("get", "/api/v2/chat/documents/no.such.0001-R"),
    ("post", "/api/v2/chat/documents/no.such.0001-R/revisions"),
    ("post", "/api/v2/chat/documents"),
])
def test_chat_document_routes_without_a_token_are_unauthorized(api_client, method, path):
    response = getattr(api_client(), method)(path)

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_a_work_plan_body_has_no_edit_rule_and_is_refused_as_retired():
    from flowgate.flow.card.document_edit.errors import GraphApiError
    from flowgate.flow.card.document_edit.rules import type_rules

    with pytest.raises(GraphApiError) as raised:
        type_rules.rule_for({"doc_id": "f.0001-WP", "type_code": "WP"})

    assert (raised.value.status, raised.value.code) == (410, "work_plan_retired")
