"""GET / POST /api/v2/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document/test-spec|test-brief[/revisions]:
the scenario (TS) of a test card read as a projection and revised by structured commands, never by a raw body.

A test card's TS is never revised as a document any more (409 ``scenario_is_api_only``, the card scenario API names
where); the reads, the caller and request checks before that refusal stay."""
import pytest

from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_card

KINDS = ("test-spec", "test-brief")


def _path(flow, node_key, kind, slot="scenario"):
    return f"/api/v2/flows/{flow['group_id']}/nodes/{node_key}/slots/{slot}/document/{kind}"


def _code(response):
    body = response.json()
    return (body.get("error") or {}).get("code") or body.get("detail")


@pytest.fixture
def card(card_flow, admin_user):
    return flow_card.test_card(card_flow, admin_user)


@pytest.fixture
def scenario(card_flow, card):
    return flow_card.line_document(card_flow, card, "scenario")


def _command(doc, kind, key="ts-1", **fields):
    payload = {"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"], "idempotency_key": key}
    payload.update(fields or ({"cases": []} if kind == "test-spec" else {"text": "Check the login page."}))
    return payload


def test_test_card_shows_its_scenario_line_and_no_report_line(card_flow, card, scenario):
    assert scenario["type_code"] == "TS"
    assert flow_card.line_document(card_flow, card, "report") is None


def test_spec_read_returns_the_snapshot_and_its_projection(client, card_flow, card, scenario):
    response = client.get(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-spec")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["doc_id"], body["revision_no"]) == (scenario["doc_id"], 0)
    assert body["projection"]["cases"] == []
    assert set(body["projection"]) >= {"contract_version", "title", "cases", "errors", "intro"}


def test_brief_read_returns_the_brief_text_projection(client, card_flow, card, scenario):
    response = client.get(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-brief")

    assert response.status_code == 200, response.text
    assert set(response.json()["projection"]) == {"text"}



@pytest.mark.parametrize("kind", KINDS)
def test_structured_read_by_anonymous_is_unauthorized(api_client, card_flow, card, kind):
    response = api_client().get(_path(card_flow, card["node_key"], kind))

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


@pytest.mark.parametrize("kind", KINDS)
def test_structured_revision_by_anonymous_is_unauthorized(api_client, card_flow, card, kind):
    response = api_client().post(_path(card_flow, card["node_key"], kind) + "/revisions", content=b"{")

    assert response.status_code == 401
    assert _code(response) == "Not authenticated", response.text


@pytest.mark.parametrize("kind", KINDS)
def test_structured_read_without_project_role_is_denied(api_client, card_flow, card, kind, outsider):
    response = api_client(outsider).get(_path(card_flow, card["node_key"], kind))

    assert response.status_code == 403
    assert _code(response) == "Forbidden", response.text


@pytest.mark.parametrize("kind", KINDS)
def test_structured_revision_by_a_viewer_is_denied(api_client, card_flow, card, scenario, kind, viewer):
    response = api_client(viewer).post(_path(card_flow, card["node_key"], kind) + "/revisions",
                                       json=_command(scenario, kind))

    assert response.status_code == 403
    assert _code(response) == "permission_denied", response.text
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("kind, fields, code, field, reason", [
    ("test-spec", {"content": "raw"}, "invalid_request", "content", "unknown_field"),
    ("test-spec", {"cases": None}, "invalid_request", "cases", "required"),
    ("test-spec", {"cases": "TC-1"}, "invalid_request", "cases", "invalid_type"),
    ("test-spec", {"cases": [], "title": 3}, "invalid_request", "title", "invalid_type"),
    ("test-brief", {"text": None}, "invalid_request", "text", "required"),
    ("test-brief", {"text": 3}, "invalid_request", "text", "invalid_type"),
    ("test-brief", {"text": "x" * 20_001}, "invalid_content", "text", "invalid_format"),
    ("test-brief", {"cases": []}, "invalid_request", "cases", "unknown_field"),
])
def test_malformed_structured_command_is_refused(client, card_flow, card, scenario, kind, fields, code, field, reason):
    payload = {key: value for key, value in _command(scenario, kind).items() if key in ("expected_doc_id",
               "expected_revision", "idempotency_key")}
    payload.update(fields)

    response = client.post(_path(card_flow, card["node_key"], kind) + "/revisions", json=payload)

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert (error["params"]["errors"][0]["field"], error["params"]["errors"][0]["reason"]) == (field, reason)
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_structured_body_that_is_not_json_is_refused(client, card_flow, card, kind):
    response = client.post(_path(card_flow, card["node_key"], kind) + "/revisions", content=b"{",
                           headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert _code(response) == "invalid_request", response.text


def test_structured_command_on_a_markdown_line_is_refused(client, card_flow, admin_user):
    node = flow_card.custom_card(card_flow, admin_user)
    doc = flow_card.line_document(card_flow, node, "instruction")

    response = client.post(_path(card_flow, node["node_key"], "test-brief", slot="instruction") + "/revisions",
                           json=_command(doc, "test-brief"))

    assert response.status_code == 422
    assert _code(response) == "invalid_content", response.text
    assert flow_card.document(doc["doc_id"])["revision_no"] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_structured_read_of_unknown_card_is_not_found(client, card_flow, card, kind):
    response = client.get(_path(card_flow, "gn_missing", kind))

    assert response.status_code == 404
    assert _code(response) == "node_not_found", response.text


def test_worker_token_cannot_revise_a_scenario(api_client, card_flow, card, scenario, admin_user):
    token = seed.tokens.issue_worker_token(scenario, admin_user)

    response = api_client(token=token["raw_token"]).post(_path(card_flow, card["node_key"], "test-spec") + "/revisions",
                                                         json=_command(scenario, "test-spec"))

    assert response.status_code == 403
    assert _code(response) == "token_kind_not_allowed", response.text


def _sent_to_the_scenario_api(response, card, scenario):
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "scenario_is_api_only"
    params = error["params"]
    assert (params["doc_id"], params["node_key"], params["scenario_id"], params["next_action"]) == (
        scenario["doc_id"], card["node_key"], None, "secure_scenario")
    assert params["secure"].endswith(f"/nodes/{card['node_key']}/test-scenario")


def test_structured_spec_revision_of_a_test_cards_scenario_is_sent_to_the_scenario_api(client, card_flow, card,
                                                                                         scenario):
    """A test card's TS is never revised as a document, before its card has a scenario too: the structured command
    (and the same command resent) is refused with the scenario API's places and the revision stays."""
    for _ in range(2):
        response = client.post(
            f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-spec/revisions",
            json=_command(scenario, "test-spec"))

        assert response.status_code == 409, response.text
        _sent_to_the_scenario_api(response, card, scenario)

    assert flow_card.document(scenario["doc_id"])["revision_no"] == 0


def test_structured_brief_revision_of_a_test_cards_scenario_is_sent_to_the_scenario_api(client, card_flow, card,
                                                                                          scenario):
    """The brief's structured command is refused the same way, resent too, and the revision stays."""
    for _ in range(2):
        response = client.post(
            f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-brief/revisions",
            json=_command(scenario, "test-brief"))

        assert response.status_code == 409, response.text
        _sent_to_the_scenario_api(response, card, scenario)

    assert flow_card.document(scenario["doc_id"])["revision_no"] == 0


def test_raw_revision_of_a_test_cards_scenario_is_sent_to_the_scenario_api(client, card_flow, card, scenario):
    response = client.post(
        f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/revisions",
        json={"expected_doc_id": scenario["doc_id"], "expected_revision": 0, "idempotency_key": "raw-1",
              "content": "# Login\n\n## Test Specification\n"})

    _sent_to_the_scenario_api(response, card, scenario)
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 0


def test_test_spec_revision_of_a_test_cards_scenario_is_sent_to_the_scenario_api(client, card_flow, card, scenario):
    response = client.post(
        f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-spec/revisions",
        json=_command(scenario, "test-spec"))

    assert response.status_code == 409, response.text
    _sent_to_the_scenario_api(response, card, scenario)


def test_test_brief_revision_of_a_test_cards_scenario_is_sent_to_the_scenario_api(client, card_flow, card, scenario):
    response = client.post(
        f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-brief/revisions",
        json=_command(scenario, "test-brief"))

    assert response.status_code == 409, response.text
    _sent_to_the_scenario_api(response, card, scenario)
