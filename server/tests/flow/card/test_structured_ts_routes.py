"""GET / POST /api/v2/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document/test-spec|test-brief[/revisions]:
the scenario (TS) of a test card read as a projection and revised by structured commands, never by a raw body."""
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


def test_test_card_shows_scenario_and_report_lines(card_flow, card, scenario):
    assert scenario["type_code"] == "TS"
    assert flow_card.line_document(card_flow, card, "report")["type_code"] == "TSR"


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


def test_brief_revision_writes_the_brief_and_reads_back(client, card_flow, card, scenario):
    saved = client.post(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-brief/revisions",
                        json=_command(scenario, "test-brief", text="Check the login page."))

    assert saved.status_code == 200, saved.text
    assert (saved.json()["revision_no"], saved.json()["replayed"]) == (1, False)
    read = client.get(_path(card_flow, card["node_key"], "test-brief"))
    assert read.status_code == 200
    assert "Check the login page." in read.json()["projection"]["text"]


def test_spec_revision_with_no_cases_is_saved(client, card_flow, card, scenario):
    response = client.post(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/test-spec/revisions",
                           json=_command(scenario, "test-spec", cases=[]))

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 1


def test_same_structured_command_resent_is_replayed(client, card_flow, card, scenario):
    path = _path(card_flow, card["node_key"], "test-brief") + "/revisions"
    client.post(path, json=_command(scenario, "test-brief"))

    again = client.post(path, json=_command(scenario, "test-brief"))

    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 1


@pytest.mark.parametrize("kind, fields", [
    ("test-spec", {"cases": [], "title": "Other."}),
    ("test-brief", {"text": "Other."}),
])
def test_stale_structured_command_is_a_conflict(client, card_flow, card, scenario, kind, fields):
    path = _path(card_flow, card["node_key"], kind) + "/revisions"
    first = client.post(path, json=_command(scenario, kind))
    assert first.status_code == 200, first.text

    response = client.post(path, json=_command(scenario, kind, key="ts-2", **fields))

    assert response.status_code == 409
    assert _code(response) == "revision_conflict", response.text
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 1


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


CASE = {"case_id": "TC-1", "title": "Login", "procedure": "Open the login page", "expected": "The form is shown",
        "check": "manual", "checker": "human"}


def _saved(response, revision):
    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == revision
    return response.json()


def test_unchanged_spec_save_keeps_the_revision(client, card_flow, card, scenario):
    path = _path(card_flow, card["node_key"], "test-spec") + "/revisions"
    _saved(client.post(path, json=_command(scenario, "test-spec", cases=[CASE])), 1)

    again = client.post(path, json=_command({**scenario, "revision_no": 1}, "test-spec", key="ts-2", cases=[CASE]))

    body = _saved(again, 1)
    assert (body["unchanged"], body["replayed"]) == (True, False)
    assert "line" in body
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 1


def test_unchanged_brief_save_keeps_the_revision(client, card_flow, card, scenario):
    path = _path(card_flow, card["node_key"], "test-brief") + "/revisions"
    _saved(client.post(path, json=_command(scenario, "test-brief", text="Check the login page.")), 1)

    again = client.post(path, json=_command({**scenario, "revision_no": 1}, "test-brief", key="ts-2", text="Check the login page."))

    assert _saved(again, 1)["unchanged"] is True
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 1


def test_spec_save_of_the_same_cases_in_another_layout_keeps_the_revision(client, card_flow, card, scenario):
    """A scenario written in another layout (by the AI or in the raw editor) saved again with nothing changed."""
    path = _path(card_flow, card["node_key"], "test-spec") + "/revisions"
    _saved(client.post(path, json=_command(scenario, "test-spec", cases=[CASE])), 1)
    content = client.get(_path(card_flow, card["node_key"], "test-spec")).json()["content"]
    spaced = content.replace("\n- ", "\n\n- ")
    assert spaced != content
    raw = client.post(f"/api/v2/flows/{card_flow['group_id']}/nodes/{card['node_key']}/slots/scenario/document/revisions",
                      json={"expected_doc_id": scenario["doc_id"], "expected_revision": 1, "idempotency_key": "raw-1", "content": spaced})
    _saved(raw, 2)

    again = client.post(path, json=_command({**scenario, "revision_no": 2}, "test-spec", key="ts-3", cases=[CASE]))

    assert _saved(again, 2)["unchanged"] is True
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 2


def test_changed_spec_save_still_raises_the_revision(client, card_flow, card, scenario):
    path = _path(card_flow, card["node_key"], "test-spec") + "/revisions"
    _saved(client.post(path, json=_command(scenario, "test-spec", cases=[CASE])), 1)

    changed = client.post(path, json=_command({**scenario, "revision_no": 1}, "test-spec", key="ts-2",
                                              cases=[{**CASE, "expected": "The form and its link are shown"}]))

    assert "unchanged" not in _saved(changed, 2)
    assert flow_card.document(scenario["doc_id"])["revision_no"] == 2
