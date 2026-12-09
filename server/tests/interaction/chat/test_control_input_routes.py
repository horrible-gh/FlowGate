"""Input errors of the card placement and the run start: the API names what it does not accept."""
import pytest

from testkit.seed import delivery_gate, interaction_chat

PLACEMENTS = [
    pytest.param({"json": {}}, "cards", id="cards-missing"),
    pytest.param({"json": {"cards": [{"label": "x", "doc_type": "ZZ"}]}}, "cards[0].doc_type", id="unknown-doc-type"),
]
STARTS = [
    pytest.param({"allow_instruction_ai": "yes"}, id="flag-not-bool"),
    pytest.param({"surprise": True}, id="unknown-field"),
]


def fields_of(response):
    return [error["field"] for error in response.json()["error"]["params"]["errors"]]


@pytest.mark.parametrize("sent, field", PLACEMENTS)
def test_placement_the_api_does_not_accept_is_refused_naming_the_field(worker_client, flow_id, root_doc, sent, field):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", **sent)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert field in fields_of(response), response.text


def test_placement_that_is_not_json_is_refused(worker_client, flow_id, root_doc):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", content=b"{not json",
                                  headers={"Content-Type": "application/json"})

    assert response.status_code == 422, response.text


@pytest.mark.parametrize("body", STARTS)
def test_start_the_api_does_not_accept_is_refused(worker_client, flow_id, card_key, body):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"


def test_two_live_roots_leave_an_empty_flow_without_a_place_to_start(worker_client, worktree_flow, admin_user, flow_id, root_doc):
    other = delivery_gate.root_document(worktree_flow, admin_user)

    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "cards": [{"label": "Build report", "doc_type": "T"}], "layout": {"direction": "horizontal"}})

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "chat_cards_root_ambiguous"
    assert response.json()["error"]["params"]["doc_ids"] == sorted([root_doc["doc_id"], other["doc_id"]]), response.text


def test_a_draft_at_its_size_limit_takes_no_more_cards_and_names_why(worker_client, worktree_flow, admin_user, flow_id, root_doc):
    keys = interaction_chat.crowded_draft(worktree_flow, admin_user, 299)

    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "cards": [{"label": "One too many", "doc_type": "T"}], "after": keys["tmp_start"],
        "layout": {"direction": "horizontal"}})

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "chat_cards_draft_invalid"
    assert {"field": "nodes", "reason": "too_many_items"} in response.json()["error"]["params"]["errors"], response.text
