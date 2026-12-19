"""A test card's TS refuses the old document path with the card scenario API's places (409 ``scenario_is_api_only``)
only after the caller's own gate: remarks written or resolved, the body saves the card document gate guards (whole
body, brief, structured cases) and the whole-TS executable run. A card whose scenario line still holds a TS of the
document era is told to have it migrated (``migrate_scenario``), never to secure a scenario the POST would refuse."""
import pytest

from flowgate.flow.card.scenario import migration
from flowgate.flow.card.settings import test_cycle
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import delivery_verify, flow_card
from testkit.seed import scenario_migration as legacy

WRITTEN = """---
test_contract_version: 2
---

# Card scenario

## Test Specification

### TC-001: list page
- procedure: open the page
- expected: a list
- check: manual
- checker: ai
"""
TEST_RUN = "/api/v1/documents/test-run"


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.test_card(card_flow, admin_user)


@pytest.fixture
def placed(card_flow, card):
    """The empty TS the placement put on the card's scenario line; the card has no scenario yet."""
    return flow_card.line_document(card_flow, card, "scenario")


@pytest.fixture
def written(card_flow, card, admin_user):
    """A TS of the document era (a contract-2 body) on the card's scenario line; the card has no scenario."""
    return legacy.card_ts(card_flow, card, admin_user, [WRITTEN])


def _body(response):
    body = response.json()
    return body["detail"] if isinstance(body.get("detail"), dict) else body


def _api_only(response, doc, card, action):
    assert response.status_code == 409, response.text
    body = _body(response)
    assert body["error"] == "scenario_is_api_only"
    assert (body["doc_id"], body["node_key"], body["next_action"]) == (doc["doc_id"], card["node_key"], action)
    return body


def _no_places(response):
    body = _body(response)
    assert not {"node_key", "scenario_id", "card_scenario", "secure"} & set(body), response.text


def test_a_card_without_a_scenario_is_told_to_secure_it(card_flow, card, placed):
    refusal = test_cycle.api_only_refusal(placed)

    assert (refusal["next_action"], refusal["question_required"], refusal["scenario_id"]) == (
        "secure_scenario", False, None)
    assert refusal["secure"] == f"POST /flowgate/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/test-scenario"
    assert "migration" not in refusal


def test_a_card_holding_a_document_era_ts_is_told_to_migrate_it_first(client, card_flow, card, written):
    refusal = test_cycle.api_only_refusal(written)

    assert (refusal["next_action"], refusal["question_required"], refusal["scenario_id"]) == (
        "migrate_scenario", True, None)
    assert "secure" not in refusal
    assert refusal["migration"]["doc_id"] == written["doc_id"]
    assert refusal["migration"]["why"] == "scenario_document_written"
    # the POST the refusal no longer names would refuse this card the same way
    secured = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{card['node_key']}/test-scenario")
    assert secured.status_code == 409 and "scenario_document_written" in secured.text

    moved = migration.migrate_ts(written["doc_id"])

    assert moved["status"] == "migrated", moved
    after = test_cycle.api_only_refusal(flow_card.document(written["doc_id"]))
    assert (after["next_action"], after["scenario_id"]) == ("use_scenario_api", moved["scenario_id"])
    assert after["cases"].endswith(f"/test-scenarios/{moved['scenario_id']}/cases")


def test_remarks_on_a_test_cards_ts_are_written_through_the_scenario_api(client, api_client, card, written, outsider):
    base = f"/api/v1/documents/{written['doc_id']}/test-spec"
    denied = api_client(outsider).post(f"{base}/cases/TC-001/remarks", json={"text": "unsorted"})
    assert denied.status_code == 403
    _no_places(denied)

    added = client.post(f"{base}/cases/TC-001/remarks", json={"text": "unsorted"})
    _api_only(added, written, card, "migrate_scenario")

    stored = legacy.remark(written, "TC-001")
    remark_id = stored["remark_id"] if isinstance(stored, dict) else stored
    resolved = client.patch(f"{base}/remarks/{remark_id}", json={"state": "resolved"})
    _api_only(resolved, written, card, "migrate_scenario")

    listed = client.get(f"{base}/remarks")
    assert listed.status_code == 200, listed.text
    assert [r["state"] for r in listed.json()["remarks"]] == ["open"]


@pytest.mark.parametrize("method, suffix, payload", [
    ("put", "test-spec", {"cases": []}),
    ("put", "test-brief", {"text": "Check the login page.", "expected_content": ""}),
    ("patch", "content", {"content": "# Login\n"}),
])
def test_a_body_save_of_a_test_cards_ts_names_the_scenario_api(client, api_client, card, placed, viewer, method,
                                                               suffix, payload):
    """Refused with the places before the card document gate (no bare ``card_document_edit_required``), after the
    route's own permission (a viewer keeps its 403)."""
    path = f"/api/v1/documents/{placed['doc_id']}/{suffix}"
    denied = getattr(api_client(viewer), method)(path, json=payload)
    assert denied.status_code == 403
    _no_places(denied)

    body = _api_only(getattr(client, method)(path, json=payload), placed, card, "secure_scenario")

    assert body["secure"].endswith(f"/nodes/{card['node_key']}/test-scenario")
    assert flow_card.document(placed["doc_id"])["revision_no"] == placed["revision_no"]


def test_the_executable_run_names_the_scenario_api_only_to_an_admitted_caller(
        client, api_client, card_flow, card, placed, outsider, admin_user):
    without_role = api_client(outsider).post(TEST_RUN, json={"doc_id": placed["doc_id"]})
    assert without_role.status_code == 403, without_role.text
    _no_places(without_role)

    other = delivery_verify.create_ts(card_flow, admin_user, WRITTEN, approved=False)   # a TS on no card
    elsewhere = seed.tokens.issue_worker_token(other, admin_user, action_scope="test_run")
    unbound = api_client(token=elsewhere["raw_token"]).post(TEST_RUN, json={"doc_id": placed["doc_id"]})
    assert unbound.status_code == 403 and unbound.json()["error"] == "user_session_required"
    _no_places(unbound)

    _api_only(client.post(TEST_RUN, json={"doc_id": placed["doc_id"]}), placed, card, "secure_scenario")
