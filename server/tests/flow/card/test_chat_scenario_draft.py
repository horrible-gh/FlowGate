"""A chat never writes cases into a test card's TS document, even before the card has its scenario: the cases go
through the card scenario API (409 ``scenario_is_api_only`` names where). A reading-mode chat is refused as before."""
import pytest

from testkit.fakes.flow_card import card_flow, card_project, chat_runs, chat_session  # noqa: F401  (fixtures)
from testkit.seed import flow_card

CASES = """# Login scenario

## Test Specification

### TC-001: login page opens
- procedure: open the login page
- expected: the login form is shown
- check: manual
- checker: human
"""


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.test_card(card_flow, admin_user)


@pytest.fixture
def scenario(card_flow, card):
    return flow_card.line_document(card_flow, card, "scenario")


def _slot_revisions(flow, card):
    return f"/api/v2/chat/flows/{flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/revisions"


def _edit(doc, key):
    return {"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"], "content": CASES,
            "idempotency_key": key}


def _review_state(doc_id):
    row = flow_card.document(doc_id)
    return row["status"], row.get("doc_review_status")


def _refused_to_the_scenario_api(response, card_flow, card, scenario):
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "scenario_is_api_only"
    params = error["params"]
    assert (params["node_key"], params["scenario_id"], params["next_action"]) == (card["node_key"], None,
                                                                                    "secure_scenario")
    assert params["secure"].endswith(f"/flows/{card_flow['group_id']}/nodes/{card['node_key']}/test-scenario")
    assert flow_card.document(scenario["doc_id"])["revision_no"] == scenario["revision_no"]


def test_edit_chat_cannot_write_cases_into_the_scenario_line(api_client, card_flow, card, scenario, chat_session):
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(_slot_revisions(card_flow, card), json=_edit(scenario, "ts-chat-1"))

    _refused_to_the_scenario_api(response, card_flow, card, scenario)


def test_edit_chat_cannot_write_cases_by_doc_id(api_client, card_flow, card, scenario, chat_session):
    chat = chat_session("edit")

    response = api_client(token=chat["raw"]).post(
        f"/api/v2/chat/documents/{scenario['doc_id']}/revisions",
        json={"expected_revision": scenario["revision_no"], "content": CASES, "idempotency_key": "ts-chat-2"})

    _refused_to_the_scenario_api(response, card_flow, card, scenario)


def test_reading_chat_cannot_write_the_scenario(api_client, card_flow, card, scenario, chat_session):
    chat = chat_session("read_only")

    response = api_client(token=chat["raw"]).post(_slot_revisions(card_flow, card), json=_edit(scenario, "ts-chat-3"))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "chat_document_edit_mode_denied"
    assert flow_card.document(scenario["doc_id"])["revision_no"] == scenario["revision_no"]
