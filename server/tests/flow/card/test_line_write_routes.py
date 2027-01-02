"""POST /api/v1/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document: a person writes a card line with no document."""
import pytest

from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import cards, flow_card


def _path(flow, node_key, slot):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/slots/{slot}/document"


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


@pytest.fixture
def emptied(card_flow, admin_user):
    """A custom card whose instruction line lost its document (deleted)."""
    node = flow_card.custom_card(card_flow, admin_user, label="Login")
    flow_card.delete_document(flow_card.line_document(card_flow, node, "instruction"), admin_user)
    return node


def test_line_without_document_written_makes_the_document_with_the_text(client, card_flow, emptied):
    response = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{emptied['node_key']}/slots/instruction/document", json={"content": "Do the login.\n"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert (body["slot"], body["doc_type"], body["bound_as_result"]) == ("instruction", "T", False)
    assert body["line"]["doc_id"] == body["doc_id"]
    assert flow_card.line_document(card_flow, emptied, "instruction")["doc_id"] == body["doc_id"]
    assert "Do the login." in flow_card.body_text(body["doc_id"])


def test_line_written_without_text_makes_an_empty_draft(client, card_flow, emptied):
    response = client.post(_path(card_flow, emptied["node_key"], "instruction"))

    assert response.status_code == 201, response.text
    doc = flow_card.document(response.json()["doc_id"])
    assert (doc["status"], doc["type_code"]) == ("draft", "T")


@pytest.mark.parametrize("locale, suffix", [("ko", "지시서"), ("en", "Instruction"), ("ja", "指示書"), ("fr", "지시서")])
def test_new_document_title_follows_the_request_locale(client, card_flow, emptied, locale, suffix):
    response = client.post(_path(card_flow, emptied["node_key"], "instruction"), json={"content": None},
                           headers={"X-Locale": locale})

    assert response.status_code == 201, response.text
    assert flow_card.document(response.json()["doc_id"])["title"] == f"Login · {suffix}"


@pytest.mark.parametrize("locale, title", [("ko", "버그"), ("en", "Bug"), ("ja", "バグレポート")])
def test_new_bug_start_document_is_titled_as_a_bug(client, card_flow, admin_user, locale, title):
    (node,) = cards.add_cards(card_flow, admin_user, ["Bug"], node_type="document", doc_type="B")
    flow_card.delete_document(flow_card.line_document(card_flow, node, "requirement"), admin_user)

    response = client.post(_path(card_flow, node["node_key"], "requirement"), json={"content": None},
                           headers={"X-Locale": locale})

    assert response.status_code == 201, response.text
    doc_id = response.json()["doc_id"]
    assert flow_card.document(doc_id)["title"] == title
    assert f"\ntitle: {title}\n" in flow_card.body_text(doc_id)


def test_line_that_shows_a_document_refuses_a_second_one(client, card_flow, admin_user):
    node = flow_card.custom_card(card_flow, admin_user)
    shown = flow_card.line_document(card_flow, node, "instruction")

    response = client.post(_path(card_flow, node["node_key"], "instruction"), json={"content": "x"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "slot_has_document"
    assert error["params"]["doc_id"] == shown["doc_id"]


def test_anonymous_request_is_unauthorized(api_client, card_flow, emptied):
    response = api_client().post(_path(card_flow, emptied["node_key"], "instruction"), json={"content": "x"})

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_worker_token_is_not_accepted(api_client, card_flow, emptied, admin_user):
    report = flow_card.line_document(card_flow, emptied, "report")
    token = seed.tokens.issue_worker_token(report, admin_user)

    response = api_client(token=token["raw_token"]).post(_path(card_flow, emptied["node_key"], "instruction"))

    assert response.status_code == 403
    assert _code(response) == "token_kind_not_allowed", response.text


@pytest.mark.parametrize("who, code", [("outsider", "Forbidden"), ("viewer", "flow_access_denied")])
def test_user_without_create_permission_is_refused_and_nothing_is_made(api_client, card_flow, emptied, who, code, request):
    user = request.getfixturevalue(who)

    response = api_client(user).post(_path(card_flow, emptied["node_key"], "instruction"), json={"content": "x"})

    assert response.status_code == 403
    assert _code(response) == code, response.text
    assert flow_card.line_document(card_flow, emptied, "instruction") is None


@pytest.mark.parametrize("payload, field, reason", [
    (["content"], "body", "not_an_object"),
    ({"content": "x", "title": "t"}, "title", "unknown_field"),
    ({"content": 7}, "content", "not_a_text"),
    ({"content": "x" * 500_001}, "content", "too_long"),
])
def test_malformed_body_is_refused_before_anything_is_made(client, card_flow, emptied, payload, field, reason):
    response = client.post(_path(card_flow, emptied["node_key"], "instruction"), json=payload)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert {"field": field, "reason": reason} in [
        {"field": item["field"], "reason": item["reason"]} for item in error["params"]["errors"]]
    assert flow_card.line_document(card_flow, emptied, "instruction") is None


def test_unknown_flow_is_not_found(client):
    response = client.post("/api/v1/flows/no-such-flow/nodes/gn_x/slots/instruction/document")

    assert response.status_code == 404
    assert _code(response) == "Resource not found", response.text


def test_unknown_card_is_not_found(client, card_flow, emptied):
    response = client.post(_path(card_flow, "gn_missing", "instruction"))

    assert response.status_code == 404
    assert _code(response) == "node_not_found", response.text


def test_slot_the_card_does_not_have_is_refused(client, card_flow, emptied):
    response = client.post(_path(card_flow, emptied["node_key"], "scenario"))

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["params"]["errors"][0]["reason"] == "not_a_slot_of_this_card"
    assert error["params"]["errors"][0]["slots"] == ["instruction", "report"]
