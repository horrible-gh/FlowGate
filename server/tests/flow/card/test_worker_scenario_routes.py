"""The worker scenario save is limited to a one-stage test card's own TS."""
import hashlib
import json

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


def test_one_stage_writer_saves_and_replays_without_consuming_its_token(
        api_client, admin_user, card_flow, scenario):
    card, doc = scenario
    token = flow_card.scenario_worker(card_flow, card, doc, admin_user)
    worker_client = api_client(token=token["raw_token"])
    payload = worker_payload(doc, CASES)
    url = f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario"
    response = worker_client.post(url, json=payload)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["revision_no"] == doc["revision_no"] + 1
    assert saved["token_consumed"] is False and saved["replayed"] is False
    assert "### TC-001: login page opens" in flow_card.body_text(doc["doc_id"])
    replay = worker_client.post(url, json=payload)
    assert replay.status_code == 200, replay.text
    assert replay.json()["replayed"] is True and replay.json()["token_consumed"] is False
    assert flow_card.document(doc["doc_id"])["revision_no"] == saved["revision_no"]

def test_scenario_history_compares_the_same_attempts_saved_revisions(
        client, api_client, admin_user, card_flow, scenario):
    from flowgate.flow.card.documents import scenario_history
    from flowgate.flow.graph.store import run_store

    card, doc = scenario
    doc = flow_card.write_line(client, card_flow, card, "scenario", worker_payload(doc, CASES)["content"])
    token = flow_card.scenario_worker(card_flow, card, doc, admin_user)
    attempt = run_store.token_attempt(token["token_id"])
    scenario_history.record_scenario_stage_start(doc["doc_id"], run_id=attempt["run_id"],
                                                  node_key=attempt["node_key"], attempt_id=attempt["attempt_id"])
    changed = CASES.replace("the login form is shown", "the login form and logo are shown")
    response = api_client(token=token["raw_token"]).post(
        f"/api/v1/documents/{doc['doc_id']}/test-spec/scenario", json=worker_payload(doc, changed))
    assert response.status_code == 200, response.text
    current = flow_card.document(doc["doc_id"])
    run = {"revision_no": current["revision_no"], "result_meta": json.dumps({"execution_token_id": token["token_id"]})}
    section = scenario_history.scenario_changes_section(current, run, "en")
    assert "## Scenario Changes" in section
    assert "| TC-001 | changed | expected |" in section
    assert "the login form is shown → the login form and logo are shown" in section
    unmapped = seed.tokens.issue_worker_token(current, admin_user, action_scope="test_run")
    run["result_meta"] = json.dumps({"execution_token_id": unmapped["token_id"]})
    assert scenario_history.scenario_changes_section(current, run, "en") == ""
