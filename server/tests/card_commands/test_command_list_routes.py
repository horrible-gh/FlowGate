import pytest

from testkit.seed import interaction_chat

ITEM = {"command": "python ok.py"}


def many(count: int) -> list[dict]:
    return [ITEM] * count


def error_of(response) -> dict:
    body = response.json()
    assert body.get("ok") is False, body
    return body["error"]


def test_read_unregistered_card_is_empty_at_version_zero(client, flow_id, card):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert (body["commands"], body["version"], body["running"], body["last_run"]) == ([], 0, False, None)
    assert body["editable"] is True


def test_read_as_viewer_is_not_editable(viewer_client, flow_id, card):
    response = viewer_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 200, response.text
    assert response.json()["editable"] is False


def test_read_without_login_is_unauthorized(anonymous_client, flow_id, card):
    response = anonymous_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Not authenticated"}


def test_read_with_worker_token_is_refused(worker_client, flow_id, card):
    response = worker_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "token_kind_not_allowed"


def test_read_without_project_role_is_denied(outsider_client, flow_id, card):
    response = outsider_client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "Forbidden"}


def test_read_unknown_flow_is_not_found(client, card):
    response = client.get(f"/api/v1/flows/proj0.none.9999/nodes/{card}/commands")

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "Resource not found"}


def test_read_unknown_card_is_not_found(client, flow_id, card):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/node_missing/commands")

    assert response.status_code == 404, response.text
    assert error_of(response)["code"] == "node_not_found"


def test_read_card_that_is_not_a_command_card_is_conflict(client, plain):
    other_flow, other_card = plain

    response = client.get(f"/api/v1/flows/{other_flow}/nodes/{other_card}/commands")

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "node_not_command_card"


def test_write_stores_trimmed_commands_with_defaults(client, flow_id, card):
    items = [{"command": "  python ok.py  "}, {"command": "python fail.py", "cwd": "sub", "timeout_seconds": 5,
                                                 "on_failure": "continue"}]

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": items})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == 1
    assert body["commands"] == [
        {"command": "python ok.py", "cwd": ".", "timeout_seconds": 300, "on_failure": "stop"},
        {"command": "python fail.py", "cwd": "sub", "timeout_seconds": 5, "on_failure": "continue"},
    ]
    read = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")
    assert read.json()["commands"] == body["commands"]


def test_write_again_moves_the_version_and_replaces_the_list(client, flow_id, card):
    client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM, ITEM]})

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": []})

    assert response.status_code == 200, response.text
    assert (response.json()["version"], response.json()["commands"]) == (2, [])


def test_write_with_matching_expected_version_succeeds(client, flow_id, card, put_commands):
    put_commands([ITEM])

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands",
                          json={"commands": [ITEM, ITEM], "expected_version": 1})

    assert response.status_code == 200, response.text
    assert response.json()["version"] == 2


def test_write_with_stale_expected_version_is_conflict(client, flow_id, card, put_commands):
    put_commands([ITEM])

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands",
                          json={"commands": [ITEM, ITEM], "expected_version": 0})

    assert response.status_code == 409, response.text
    error = error_of(response)
    assert (error["code"], error["params"]["version"]) == ("commands_changed", 1)
    read = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands").json()
    assert (read["version"], len(read["commands"])) == (1, 1)


def test_write_as_viewer_is_denied_and_stores_nothing(viewer_client, client, flow_id, card):
    response = viewer_client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "flow_access_denied"
    assert client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands").json()["version"] == 0


def test_write_without_login_is_unauthorized(anonymous_client, flow_id, card):
    response = anonymous_client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Not authenticated"}


def test_write_with_worker_token_is_refused(worker_client, flow_id, card):
    response = worker_client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 403, response.text
    assert error_of(response)["code"] == "token_kind_not_allowed"


def test_write_to_card_that_is_not_a_command_card_is_conflict(client, plain):
    other_flow, other_card = plain

    response = client.put(f"/api/v1/flows/{other_flow}/nodes/{other_card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "node_not_command_card"


def test_write_to_unknown_card_is_not_found(client, flow_id, card):
    response = client.put(f"/api/v1/flows/{flow_id}/nodes/node_missing/commands", json={"commands": [ITEM]})

    assert response.status_code == 404, response.text
    assert error_of(response)["code"] == "node_not_found"


def test_write_to_disposed_flow_is_refused(client, flow, flow_id, card):
    interaction_chat.dispose_flow(flow)

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "flow_disposed"


def test_write_without_command_tables_is_unavailable(no_command_tables, client, flow_id, card):
    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": [ITEM]})

    assert response.status_code == 409, response.text
    assert error_of(response)["code"] == "command_cards_unavailable"


def test_read_without_command_tables_is_empty(no_command_tables, client, flow_id, card):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands")

    assert response.status_code == 200, response.text
    assert (response.json()["commands"], response.json()["version"]) == ([], 0)


INVALID_BODIES = [
    pytest.param([ITEM], "body", "not_an_object", id="body-is-a-list"),
    pytest.param({"expected_version": 0}, "commands", "not_a_list", id="commands-missing"),
    pytest.param({"commands": [], "extra": 1}, "extra", "unknown_field", id="unknown-body-field"),
    pytest.param({"commands": many(51)}, "commands", "more_than:50", id="too-many-commands"),
    pytest.param({"commands": ["python ok.py"]}, "commands[0]", "not_an_object", id="item-not-an-object"),
    pytest.param({"commands": [{"command": "python", "shell": True}]}, "commands[0].shell", "unknown_field",
                 id="unknown-item-field"),
    pytest.param({"commands": [{"command": "   "}]}, "commands[0].command", "invalid_command", id="blank-command"),
    pytest.param({"commands": [{}]}, "commands[0].command", "invalid_command", id="command-missing"),
    pytest.param({"commands": [{"command": "python\nok.py"}]}, "commands[0].command", "invalid_command",
                 id="control-character"),
    pytest.param({"commands": [{"command": "python " + "a" * 2000}]}, "commands[0].command", "invalid_command",
                 id="command-too-long"),
    pytest.param({"commands": [{"command": 'echo "open'}]}, "commands[0].command", "unbalanced_quote",
                 id="unbalanced-quote"),
    pytest.param({"commands": [{"command": "python", "cwd": "/etc"}]}, "commands[0].cwd", "invalid_cwd",
                 id="absolute-cwd"),
    pytest.param({"commands": [{"command": "python", "cwd": "../out"}]}, "commands[0].cwd", "invalid_cwd",
                 id="cwd-leaves-worktree"),
    pytest.param({"commands": [{"command": "python", "cwd": "c:/tools"}]}, "commands[0].cwd", "invalid_cwd",
                 id="drive-cwd"),
    pytest.param({"commands": [{"command": "python", "timeout_seconds": 0}]}, "commands[0].timeout_seconds",
                 "not_in:1..3600", id="timeout-zero"),
    pytest.param({"commands": [{"command": "python", "timeout_seconds": 3601}]}, "commands[0].timeout_seconds",
                 "not_in:1..3600", id="timeout-over-the-limit"),
    pytest.param({"commands": [{"command": "python", "timeout_seconds": True}]}, "commands[0].timeout_seconds",
                 "not_in:1..3600", id="timeout-is-a-boolean"),
    pytest.param({"commands": [{"command": "python", "on_failure": "ignore"}]}, "commands[0].on_failure",
                 "not_one_of:stop,continue", id="unknown-on-failure"),
    pytest.param({"commands": [], "expected_version": -1}, "expected_version", "not_a_version", id="negative-version"),
    pytest.param({"commands": [], "expected_version": "1"}, "expected_version", "not_a_version",
                 id="version-is-text"),
    pytest.param({"commands": [], "expected_version": True}, "expected_version", "not_a_version",
                 id="version-is-a-boolean"),
]


@pytest.mark.parametrize(("body", "field", "reason"), INVALID_BODIES)
def test_write_invalid_input_is_refused_and_stores_nothing(client, flow_id, card, body, field, reason):
    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json=body)

    assert response.status_code == 422, response.text
    error = error_of(response)
    assert error["code"] == "invalid_request"
    assert {"field": field, "reason": reason} in error["params"]["errors"]
    assert client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/commands").json()["version"] == 0


def test_write_reports_every_bad_item_at_once(client, flow_id, card):
    body = {"commands": [{"command": " "}, {"command": "python", "cwd": "/etc"}, {"command": "python", "on_failure": "x"}]}

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json=body)

    assert response.status_code == 422, response.text
    fields = {entry["field"] for entry in error_of(response)["params"]["errors"]}
    assert fields == {"commands[0].command", "commands[1].cwd", "commands[2].on_failure"}
