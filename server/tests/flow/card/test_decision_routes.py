"""GET /api/v1/flows/{flow_id}/nodes/{node_key}/documents/decisions and
POST /api/v1/flows/{flow_id}/nodes/{node_key}/documents/{slot}/decision: a person approves a card document."""
import pytest

from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_card


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


def _base(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/documents"


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.custom_card(card_flow, admin_user)


def test_decision_view_shows_context_documents_and_capabilities(client, card_flow, card):
    response = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/documents/decisions")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["node_key"], body["decision_version"]) == (card["node_key"], 0)
    assert set(body["documents"]) == {"instruction", "report"}
    assert body["documents"]["instruction"]["doc_id"] == flow_card.line_document(card_flow, card, "instruction")["doc_id"]
    assert set(body["context"]) >= {"run_id", "attempt_id", "graph_revision_no", "documents"}
    assert set(body["capabilities"]["instruction"]) == {"approve", "reject"}


def test_empty_document_cannot_be_approved(client, card_flow, card):
    response = client.post(_base(card_flow, card["node_key"]) + "/instruction/decision",
                           json=flow_card.decision_request(client, card_flow, card, "instruction"))

    assert response.status_code == 409, response.text
    assert _code(response) == "document_decision_gate_refused", response.text


def test_written_document_is_approved_once_and_the_resend_replays(client, card_flow, card):
    doc = flow_card.write_line(client, card_flow, card, "instruction", "Write the login page.\n")
    path = _base(card_flow, card["node_key"]) + "/instruction/decision"
    request = flow_card.decision_request(client, card_flow, card, "instruction")

    first = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/documents/instruction/decision",
                        json=request)
    again = client.post(path, json=request)

    assert first.status_code == 200, first.text
    assert first.json()["changed_slots"] == ["instruction"] and first.json()["replayed"] is False
    assert first.json()["decision_version"] == 1
    assert flow_card.document(doc["doc_id"])["doc_review_status"] == "approved"
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert again.json()["request_id"] == first.json()["request_id"]


def test_reused_request_key_with_another_request_is_refused(client, card_flow, card):
    flow_card.write_line(client, card_flow, card, "instruction", "Write the login page.\n")
    path = _base(card_flow, card["node_key"]) + "/instruction/decision"
    request = flow_card.decision_request(client, card_flow, card, "instruction")
    assert client.post(path, json=request).status_code == 200

    response = client.post(path, json={**request, "expected_revision": request["expected_revision"] + 1})

    assert response.status_code == 409
    assert _code(response) == "document_decision_request_conflict", response.text


def test_stale_context_is_refused_and_nothing_changes(client, card_flow, card):
    doc = flow_card.write_line(client, card_flow, card, "instruction", "Write the login page.\n")
    request = flow_card.decision_request(client, card_flow, card, "instruction", expected_decision_version=7)

    response = client.post(_base(card_flow, card["node_key"]) + "/instruction/decision", json=request)

    assert response.status_code == 409
    assert _code(response) == "document_decision_context_changed", response.text
    assert flow_card.document(doc["doc_id"])["doc_review_status"] is None


def test_document_of_another_slot_is_refused(client, card_flow, card):
    report = flow_card.line_document(card_flow, card, "report")
    request = flow_card.decision_request(client, card_flow, card, "instruction", doc_id=report["doc_id"])

    response = client.post(_base(card_flow, card["node_key"]) + "/instruction/decision", json=request)

    assert response.status_code == 409
    assert _code(response) == "document_slot_mismatch", response.text


@pytest.mark.parametrize("change, field, reason", [
    (None, "body", "not_an_object"),
    ({"verdict": "ok"}, "verdict", "unknown_field"),
    ({"action": "merge"}, "action", "invalid_action"),
    ({"expected_revision": -1}, "expected_revision", "required_version"),
    ({"expected_decision_version": "0"}, "expected_decision_version", "required_version"),
    ({"doc_id": " "}, "doc_id", "required"),
    ({"expected_context": []}, "expected_context", "required"),
    ({"request_key": "bad key"}, "request_key", "invalid_key"),
])
def test_malformed_decision_is_refused(client, card_flow, card, change, field, reason):
    request = flow_card.decision_request(client, card_flow, card, "instruction")
    payload = ["not", "an", "object"] if change is None else {**request, **change}

    response = client.post(_base(card_flow, card["node_key"]) + "/instruction/decision", json=payload)

    assert response.status_code == 422, response.text
    errors = response.json()["error"]["params"]["errors"]
    assert {"field": field, "reason": reason} in errors


@pytest.mark.parametrize("method", ["get", "post"])
def test_anonymous_request_is_unauthorized(api_client, card_flow, card, method):
    if method == "get":
        response = api_client().get(_base(card_flow, card["node_key"]) + "/decisions")
    else:
        response = api_client().post(_base(card_flow, card["node_key"]) + "/instruction/decision", json={})

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


def test_decision_view_without_project_role_is_denied(api_client, card_flow, card, outsider):
    response = api_client(outsider).get(_base(card_flow, card["node_key"]) + "/decisions")

    assert response.status_code == 403
    assert _code(response) == "Forbidden", response.text


def test_decision_by_a_viewer_is_denied(client, api_client, card_flow, card, viewer):
    request = flow_card.decision_request(client, card_flow, card, "instruction")

    response = api_client(viewer).post(_base(card_flow, card["node_key"]) + "/instruction/decision", json=request)

    assert response.status_code == 403
    assert _code(response) == "flow_access_denied", response.text


def test_decision_view_of_unknown_flow_or_card_is_not_found(client, card_flow, card):
    flow_missing = client.get("/api/v1/flows/no-such-flow/nodes/gn_x/documents/decisions")
    node_missing = client.get(_base(card_flow, "gn_missing") + "/decisions")

    assert (flow_missing.status_code, _code(flow_missing)) == (404, "Resource not found")
    assert (node_missing.status_code, _code(node_missing)) == (404, "node_not_found")
