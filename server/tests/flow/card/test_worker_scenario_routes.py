"""The worker scenario save is limited to a one-stage test card's own TS, and even that writer no longer writes a test
card's TS document: it is sent to the card scenario API (409 ``scenario_is_api_only``) after its own scope checks."""
import hashlib

import pytest

from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401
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
def scenario(card_flow, admin_user):
    card = flow_card.test_card(card_flow, admin_user)
    return card, flow_card.line_document(card_flow, card, "scenario")


def test_user_session_cannot_use_the_worker_scenario_save(client, scenario):
    _, doc = scenario
    response = client.post(f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario",
                           json={"expected_revision": doc["revision_no"], "content": CASES})
    assert response.status_code == 403
    assert response.json()["error"] == "test_run_token_required"
    assert flow_card.document(doc["doc_id"])["revision_no"] == doc["revision_no"]


@pytest.mark.parametrize("scope,code", [("edit", "test_run_scope_forbidden"), ("test_run", "scenario_write_forbidden")])
def test_wrong_scope_or_unmapped_token_cannot_save(api_client, admin_user, scenario, scope, code):
    _, doc = scenario
    token = seed.tokens.issue_worker_token(doc, admin_user, action_scope=scope)
    worker_client = api_client(token=token["raw_token"])
    response = worker_client.post(f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario",
                                  json={"expected_revision": doc["revision_no"], "content": CASES})
    assert response.status_code == 403
    assert response.json()["error"] == code
    assert flow_card.document(doc["doc_id"])["revision_no"] == doc["revision_no"]


def test_two_stage_writer_cannot_change_the_approved_scenario(api_client, admin_user, card_flow, scenario):
    card, doc = scenario
    token = flow_card.scenario_worker(card_flow, card, doc, admin_user, two_stage=True)
    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario",
        json={"expected_revision": doc["revision_no"], "content": CASES})
    assert response.status_code == 403, response.text
    assert response.json()["error"] == "scenario_write_forbidden"
    assert flow_card.document(doc["doc_id"])["revision_no"] == doc["revision_no"]


def worker_payload(doc, cases):
    header, separator, _ = flow_card.body_text(doc["doc_id"]).partition("\n---\n")
    assert separator and header.startswith("---\n")
    if "\ntest_contract_version:" not in header:
        header += "\ntest_contract_version: 2"
    content = header + separator + "\n" + cases
    return {"expected_revision": doc["revision_no"], "content": content,
            "body_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(), "body_chars": len(content)}


def test_one_stage_writer_is_sent_to_the_scenario_api_without_consuming_its_token(
        api_client, admin_user, card_flow, scenario):
    """The writer this route admits (its own TS, the active one-stage attempt) no longer writes the TS document: 409
    ``scenario_is_api_only`` with the card's places, the revision unchanged and the token still usable."""
    card, doc = scenario
    token = flow_card.scenario_worker(card_flow, card, doc, admin_user)
    worker_client = api_client(token=token["raw_token"])
    url = f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario"
    for _ in range(2):
        response = worker_client.post(url, json=worker_payload(doc, CASES))
        assert response.status_code == 409, response.text
        body = response.json()
        assert body["error"] == "scenario_is_api_only"
        assert (body["node_key"], body["scenario_id"], body["next_action"]) == (card["node_key"], None,
                                                                                "secure_scenario")
        assert body["secure"].endswith(f"/flows/{card_flow['group_id']}/nodes/{card['node_key']}/test-scenario")
    assert flow_card.document(doc["doc_id"])["revision_no"] == doc["revision_no"]
    assert "### TC-001: login page opens" not in (flow_card.body_text(doc["doc_id"]) or "")
