"""Card run settings: ``GET``/``PATCH /api/v1/flows/{flow_id}/nodes/{node_key}/settings`` (one value per PATCH,
the settings version and context guards, the card's Hold)."""
import json

import pytest

from flowgate.flow.card.settings import repository
from flowgate.workspace.document.workflow import process
from testkit.fakes.flow_card import card_flow, card_project, outsider, viewer  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


def settings_path(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/settings"


def code_of(response):
    return response.json()["error"]["code"]


def reasons_of(response):
    return {(e["field"], e["reason"]) for e in response.json()["error"]["params"]["errors"]}


@pytest.fixture
def keys(card_flow, admin_user):
    """A work card ``a`` and a confirm card ``g`` on the Flow's draft."""
    return flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.gate("g")])["keys"]


@pytest.fixture
def path(card_flow, keys):
    return settings_path(card_flow, keys["a"])


def test_work_card_settings_show_values_defaults_and_choices(client, path, keys):
    response = client.get(path)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["node_key"], body["card_kind"], body["locked"]) == (keys["a"], "run", False)
    assert body["settings_capability"] == {"editable": True, "reason": None}
    assert body["settings_version"] >= 0
    assert set(body["context"]) == {"run_id", "graph_revision_no", "draft_version"}
    assert body["fields"]["instruction"] == {"value": "use", "stored": False, "default": "use",
                                             "choices": ["use", "omit"]}
    assert body["fields"]["hold"]["value"] is False
    assert list(body["fields"])[-1] == "hold"


def test_confirm_card_settings_are_the_check_fields(client, card_flow, keys):
    response = client.get(settings_path(card_flow, keys["g"]))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["card_kind"] == "check"
    assert {"auto_approve", "merge_mode", "push", "hold"} <= set(body["fields"])
    assert "lock_reason" in body and "merge_target_options" in body


def test_patch_saves_one_value_and_moves_the_version(client, card_flow, keys, path):
    before = client.get(path).json()["settings_version"]

    response = client.patch(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/settings",
                            json={"field": "instruction", "value": "omit"})
    again = client.get(path)

    assert response.status_code == 200, response.text
    assert response.json()["fields"]["instruction"]["value"] == "omit"
    assert response.json()["clamped"] is False
    assert again.json()["fields"]["instruction"]["stored"] is True
    assert again.json()["settings_version"] == before + 1


def test_null_value_returns_the_setting_to_its_default(client, path):
    assert client.patch(path, json={"field": "instruction", "value": "omit"}).status_code == 200

    response = client.patch(path, json={"field": "instruction", "value": None})

    assert response.status_code == 200, response.text
    assert response.json()["fields"]["instruction"] == {"value": "use", "stored": False, "default": "use",
                                                        "choices": ["use", "omit"]}


@pytest.mark.parametrize("sent, kept", [(60, 1800), (99999, 14400)])
def test_time_limit_out_of_range_is_moved_to_the_edge(client, path, sent, kept):
    response = client.patch(path, json={"field": "time_limit_sec", "value": sent})

    assert response.status_code == 200, response.text
    assert response.json()["clamped"] is True
    assert response.json()["fields"]["time_limit_sec"]["value"] == kept


def test_old_minutes_field_is_saved_as_seconds(client, path):
    response = client.patch(path, json={"field": "time_limit", "value": 45})

    assert response.status_code == 200, response.text
    assert response.json()["fields"]["time_limit_sec"]["value"] == 2700


@pytest.mark.parametrize("body, expected", [
    ({"value": 1}, ("field", "required")),
    ({"field": "instruction"}, ("value", "required")),
    ({"field": "instruction", "value": "use", "colour": 1}, ("colour", "unknown_field")),
    ({"field": "instruction", "value": "use", "expected_settings_version": True},
     ("expected_settings_version", "not_a_version")),
    ({"field": "instruction", "value": "use", "expected_context": {"run_id": None}},
     ("expected_context", "invalid_context")),
    (["instruction"], ("body", "not_an_object")),
])
def test_patch_with_a_bad_body_is_refused(client, path, body, expected):
    response = client.patch(path, json=body)

    assert response.status_code == 422, response.text
    assert code_of(response) == "invalid_request"
    assert expected in reasons_of(response)


@pytest.mark.parametrize("body, expected", [
    ({"field": "auto_approve", "value": True}, ("field", "not_a_setting_of_this_card")),
    ({"field": "instruction", "value": "maybe"}, ("value", "not_a_choice")),
    ({"field": "time_limit_sec", "value": "1h"}, ("value", "not_an_integer")),
    ({"field": "run_ai", "value": "no-such-ai"}, ("value", "ai_not_selectable")),
    ({"field": "hold", "value": "on"}, ("value", "not_a_boolean")),
])
def test_value_that_does_not_fit_the_card_is_refused(client, path, body, expected):
    before = client.get(path).json()["settings_version"]

    response = client.patch(path, json=body)

    assert response.status_code == 422, response.text
    assert expected in reasons_of(response)
    assert client.get(path).json()["settings_version"] == before


def test_bad_context_query_is_refused(client, path):
    broken = client.get(path, params={"context": "{not json"})
    wrong = client.get(path, params={"context": json.dumps({"run_id": None})})

    assert broken.status_code == 422 and ("context", "invalid_context") in reasons_of(broken)
    assert wrong.status_code == 422 and ("context", "invalid_context") in reasons_of(wrong)


def test_matching_context_query_is_reported(client, path):
    context = client.get(path).json()["context"]

    response = client.get(path, params={"context": json.dumps(context)})

    assert response.status_code == 200, response.text
    assert response.json()["context_matches"] is True


def test_stale_settings_version_is_refused(client, path):
    assert client.patch(path, json={"field": "instruction", "value": "omit"}).status_code == 200

    response = client.patch(path, json={"field": "instruction", "value": "use", "expected_settings_version": 0})

    assert response.status_code == 409, response.text
    assert code_of(response) == "gate_context_changed"
    assert response.json()["error"]["params"]["reason"] == "settings_version"


def test_stale_context_is_refused_after_the_draft_moves(client, card_flow, admin_user, keys, path):
    context = client.get(path).json()["context"]
    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("a"), keys["a"]),
                                                 flow_graph.kept(flow_graph.gate("g"), keys["g"]),
                                                 flow_graph.card("c")])

    response = client.patch(path, json={"field": "instruction", "value": "omit", "expected_context": context})

    assert response.status_code == 409, response.text
    assert code_of(response) == "gate_context_changed"
    assert response.json()["error"]["params"]["reason"] == "settings_context"


def test_hold_is_set_and_released(client, path):
    held = client.patch(path, json={"field": "hold", "value": True})
    released = client.patch(path, json={"field": "hold", "value": None})

    assert held.status_code == 200, held.text
    assert held.json()["fields"]["hold"] == {"value": True, "stored": True, "default": False,
                                             "choices": [True, False]}
    assert released.status_code == 200, released.text
    assert released.json()["fields"]["hold"]["stored"] is False


@pytest.mark.parametrize("node", [
    flow_graph.root("n"), flow_graph.gate("n"), flow_graph.join("n"),
    {"alias": "n", "node_type": "exec", "label": "Command"}], ids=["requirement", "confirm", "join", "command"])
def test_hold_is_a_setting_of_every_other_card_type(client, card_flow, admin_user, node):
    path = settings_path(card_flow, flow_graph.save_draft(card_flow, admin_user, [node])["keys"]["n"])

    shown = client.get(path).json()["fields"]["hold"]
    held = client.patch(path, json={"field": "hold", "value": True})
    released = client.patch(path, json={"field": "hold", "value": False})

    assert shown["value"] is False
    assert held.status_code == 200 and held.json()["fields"]["hold"]["value"] is True, held.text
    assert released.status_code == 200 and released.json()["fields"]["hold"]["stored"] is False, released.text


@pytest.mark.parametrize("alias", ["s", "start", "end"])
def test_a_subflow_its_start_and_its_end_have_no_settings(client, card_flow, admin_user, alias):
    keys = flow_graph.with_subflow(card_flow, admin_user)
    path = settings_path(card_flow, keys[alias])
    before = client.get(path).json()

    refused = [client.patch(path, json={"field": "hold", "value": value}) for value in (True, False, None)]
    refused.append(client.patch(path, json={"field": "instruction", "value": "omit"}))

    assert before["fields"] == {}
    for response in refused:
        assert response.status_code == 422, response.text
        assert reasons_of(response) == {("field", "not_a_setting_of_this_card")}
    after = client.get(path).json()
    assert (after["fields"], after["settings_version"]) == ({}, before["settings_version"])
    assert repository.values(card_flow["group_id"], keys[alias]) == {}


def test_a_card_inside_a_subflow_is_held_and_released(client, card_flow, admin_user):
    path = settings_path(card_flow, flow_graph.with_subflow(card_flow, admin_user)["x"])

    held = client.patch(path, json={"field": "hold", "value": True})
    released = client.patch(path, json={"field": "hold", "value": None})

    assert held.status_code == 200 and held.json()["fields"]["hold"]["value"] is True, held.text
    assert released.status_code == 200 and released.json()["fields"]["hold"]["stored"] is False, released.text


def test_settings_of_an_unknown_card_or_flow_are_not_found(client, card_flow, keys):
    unknown_card = client.get(settings_path(card_flow, "gn_missing"))
    unknown_patch = client.patch(settings_path(card_flow, "gn_missing"), json={"field": "instruction", "value": "use"})
    unknown_flow = client.get(f"/api/v1/flows/{card_flow['group_id']}x/nodes/{keys['a']}/settings")

    assert unknown_card.status_code == 404 and code_of(unknown_card) == "node_not_found"
    assert unknown_patch.status_code == 404 and code_of(unknown_patch) == "node_not_found"
    assert unknown_flow.status_code == 404, unknown_flow.text


def test_settings_refuse_an_anonymous_caller_and_an_outsider(api_client, path, outsider):
    anonymous, other = api_client(), api_client(outsider)

    assert anonymous.get(path).status_code == 401
    assert anonymous.patch(path, json={"field": "instruction", "value": "omit"}).status_code == 401
    read = other.get(path)
    write = other.patch(path, json={"field": "instruction", "value": "omit"})
    assert read.status_code == 403, read.text
    assert write.status_code == 403, write.text


def test_viewer_reads_settings_locked_and_cannot_change_them(api_client, path, viewer):
    viewer_client = api_client(viewer)

    read = viewer_client.get(path)
    write = viewer_client.patch(path, json={"field": "instruction", "value": "omit"})

    assert read.status_code == 200, read.text
    assert read.json()["locked"] is True
    assert read.json()["settings_capability"] == {"editable": False, "reason": "forbidden"}
    assert write.status_code == 403 and code_of(write) == "flow_access_denied"


def test_settings_change_on_a_disposed_flow_is_refused(client, card_flow, path):
    assert process.dispose_group(card_flow["group_id"], "other", "Dropped")["status"] == "success"

    response = client.patch(path, json={"field": "instruction", "value": "omit"})

    assert response.status_code == 409, response.text
    assert code_of(response) == "flow_disposed"


def test_running_card_settings_are_locked_while_a_waiting_card_takes_its_own(client, card_flow, admin_user,
                                                                           ai_executor):
    ai_executor.hold()
    try:
        line = flow_graph.working_line(card_flow, admin_user, 2)
        flow_graph.start(card_flow, admin_user)
        running, waiting = (settings_path(card_flow, line["keys"][alias]) for alias in ("a", "b"))

        read = client.get(running)
        locked = client.patch(running, json={"field": "time_limit_sec", "value": 3600})
        hold = client.patch(running, json={"field": "hold", "value": True})
        taken = client.patch(waiting, json={"field": "time_limit_sec", "value": 3600})
    finally:
        ai_executor.release()

    assert read.status_code == 200 and read.json()["node_running"] is True
    assert read.json()["settings_capability"]["editable"] is False
    assert locked.status_code == 409 and code_of(locked) == "node_settings_locked", locked.text
    # Hold is not a locked setting: a running run takes it on an open card too (flow.graph.run.hold)
    assert hold.status_code == 200 and hold.json()["fields"]["hold"]["value"] is True, hold.text
    assert taken.status_code == 200, taken.text
    assert taken.json()["fields"]["time_limit_sec"]["value"] == 3600
