"""GET / POST /api/v2/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document[/revisions]: a person reads and
revises the document a card line shows."""
import pytest

from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_card


def _path(flow, node_key, slot="instruction"):
    return f"/api/v2/flows/{flow['group_id']}/nodes/{node_key}/slots/{slot}/document"


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.custom_card(card_flow, admin_user)


@pytest.fixture
def instruction(card_flow, card):
    return flow_card.line_document(card_flow, card, "instruction")


def _revision(doc, content="Write the login page.\n", key="edit-1", **overrides):
    return {"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"], "content": content,
            "idempotency_key": key, **overrides}


# ── read ─────────────────────────────────────────────────────────────────────

def test_line_document_read_returns_body_revision_and_line(client, card_flow, card, instruction):
    response = client.get(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/instruction/document")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["revision_no"], body["body_state"]) == (instruction["doc_id"], 0, "readable")
    assert body["content"].startswith("---")
    assert body["line"]["slot"] == "instruction" and body["line"]["has_body"] is False


def test_read_by_anonymous_is_unauthorized(api_client, card_flow, card, instruction):
    response = api_client().get(_path(card_flow, card["node_key"]))

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_read_with_worker_token_is_refused(api_client, card_flow, card, instruction, admin_user):
    token = seed.tokens.issue_worker_token(instruction, admin_user)

    response = api_client(token=token["raw_token"]).get(_path(card_flow, card["node_key"]))

    assert response.status_code == 403
    assert _code(response) == "token_kind_not_allowed", response.text


def test_read_without_project_role_is_denied_without_document_facts(api_client, card_flow, card, outsider):
    response = api_client(outsider).get(_path(card_flow, card["node_key"]))

    assert response.status_code == 403
    assert _code(response) == "Forbidden", response.text
    assert "doc_id" not in response.text


def test_read_of_a_line_without_document_is_not_found(client, card_flow, card, instruction, admin_user):
    flow_card.delete_document(instruction, admin_user)

    response = client.get(_path(card_flow, card["node_key"]))

    assert response.status_code == 404
    assert _code(response) == "no_document", response.text


@pytest.mark.parametrize("node_key, slot, status, code", [
    ("gn_missing", "instruction", 404, "node_not_found"),
    (None, "scenario", 422, "card_binding_missing"),
])
def test_read_of_unknown_card_or_slot_is_refused(client, card_flow, card, node_key, slot, status, code):
    response = client.get(_path(card_flow, node_key or card["node_key"], slot))

    assert response.status_code == status
    assert response.json()["error"]["code"] == code


# ── revise ───────────────────────────────────────────────────────────────────

def test_revision_saves_the_body_and_adds_one_revision(client, card_flow, card, instruction):
    response = client.post(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/instruction/document/revisions", json=_revision(instruction))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["revision_no"], body["replayed"]) == (instruction["doc_id"], 1, False)
    assert body["line"]["has_body"] is True
    text = flow_card.body_text(instruction["doc_id"])
    assert text.startswith("---") and "Write the login page." in text   # the card's front matter is kept


def test_resend_with_the_same_key_replays_without_a_new_revision(client, card_flow, card, instruction):
    path = _path(card_flow, card["node_key"]) + "/revisions"
    first = client.post(path, json=_revision(instruction))

    again = client.post(path, json=_revision(instruction))

    assert first.status_code == again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["revision_no"] == 1
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 1


def test_same_key_with_another_body_is_refused(client, card_flow, card, instruction):
    path = _path(card_flow, card["node_key"]) + "/revisions"
    client.post(path, json=_revision(instruction))

    response = client.post(path, json=_revision(instruction, content="Another body.\n"))

    assert response.status_code == 409
    assert _code(response) == "idempotency_key_reused", response.text
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 1


def test_stale_expected_revision_is_a_conflict_and_writes_nothing(client, card_flow, card, instruction):
    path = _path(card_flow, card["node_key"]) + "/revisions"
    client.post(path, json=_revision(instruction))

    response = client.post(path, json=_revision(instruction, content="Late.\n", key="edit-2"))

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "revision_conflict"
    assert (error["params"]["revision_no"], error["params"]["expected_revision"]) == (1, 0)
    assert "Late." not in flow_card.body_text(instruction["doc_id"])


def test_other_expected_document_is_refused_as_slot_changed(client, card_flow, card, instruction):
    report = flow_card.line_document(card_flow, card, "report")

    response = client.post(_path(card_flow, card["node_key"]) + "/revisions",
                           json=_revision(instruction, expected_doc_id=report["doc_id"]))

    assert response.status_code == 409
    assert _code(response) == "slot_document_changed", response.text


def test_revision_by_anonymous_is_unauthorized_before_the_body_is_read(api_client, card_flow, card):
    response = api_client().post(_path(card_flow, card["node_key"]) + "/revisions", content=b"not json")

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_revision_by_a_viewer_is_denied(api_client, card_flow, card, instruction, viewer):
    response = api_client(viewer).post(_path(card_flow, card["node_key"]) + "/revisions", json=_revision(instruction))

    assert response.status_code == 403
    assert _code(response) == "permission_denied", response.text
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("payload, code, reason", [
    (b"{broken", "invalid_request", "invalid_format"),
    (b"[]", "invalid_request", "invalid_format"),
    ({"actor": "someone"}, "invalid_request", "unknown_field"),
    ({"expected_revision": None}, "expected_revision_missing", "required"),
    ({"expected_revision": "0"}, "expected_revision_missing", "invalid_type"),
    ({"expected_revision": -1}, "expected_revision_missing", "invalid_format"),
    ({"idempotency_key": None}, "invalid_request", "required"),
    ({"idempotency_key": "bad key!"}, "invalid_request", "invalid_format"),
    ({"content": 5}, "invalid_content", "invalid_type"),
    ({"expected_doc_id": ""}, "card_binding_missing", "invalid_format"),
])
def test_malformed_revision_is_refused_without_a_write(client, card_flow, card, instruction, payload, code, reason):
    path = _path(card_flow, card["node_key"]) + "/revisions"
    if isinstance(payload, bytes):
        response = client.post(path, content=payload, headers={"Content-Type": "application/json"})
    else:
        response = client.post(path, json={**_revision(instruction), **payload})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == code
    assert error["params"]["errors"][0]["reason"] == reason
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 0


def test_blank_body_is_refused_as_empty(client, card_flow, card, instruction):
    response = client.post(_path(card_flow, card["node_key"]) + "/revisions", json=_revision(instruction, content="  \n"))

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_content"
    assert flow_card.document(instruction["doc_id"])["revision_no"] == 0


def test_uploaded_header_is_replaced_by_the_stored_one(client, card_flow, card, instruction):
    text = flow_card.body_text(instruction["doc_id"]).replace(instruction["doc_id"], f"{instruction['doc_id']}9")

    response = client.post(_path(card_flow, card["node_key"]) + "/revisions",
                           json=_revision(instruction, content=text + "\nBody.\n"))

    assert response.status_code == 200, response.text
    stored = flow_card.body_text(instruction["doc_id"])
    assert f"{instruction['doc_id']}9" not in stored and "Body." in stored


def test_revision_of_a_line_without_document_is_not_found(client, card_flow, card, instruction, admin_user):
    flow_card.delete_document(instruction, admin_user)

    response = client.post(_path(card_flow, card["node_key"]) + "/revisions", json=_revision(instruction))

    assert response.status_code == 404
    assert _code(response) == "no_document", response.text
