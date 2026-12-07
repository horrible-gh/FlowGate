"""Command templates of the system scope: registry, variable resolution and execution (administrators only)."""
import pytest


def add_command(client, name="greet", template="echo hello"):
    response = client.post("/api/v1/commands", json={"name": name, "template": template})
    assert response.status_code == 201, response.text
    return response.json()


def test_create_command_returns_the_stored_command(client):
    created = add_command(client)

    assert created["name"] == "greet" and created["template"] == "echo hello" and created["command_id"]
    listed = client.get("/api/v1/commands")
    assert listed.status_code == 200
    assert [row["name"] for row in listed.json()["commands"]] == ["greet"]


def test_list_commands_is_sorted_by_name(client):
    add_command(client, name="zeta")
    add_command(client, name="alpha")

    response = client.get("/api/v1/commands")

    assert [row["name"] for row in response.json()["commands"]] == ["alpha", "zeta"]


@pytest.mark.parametrize("payload", [
    {"name": "1bad", "template": "echo x"},
    {"name": "has space", "template": "echo x"},
    {"name": "ok", "template": "   "},
    {"name": "ok"},
])
def test_create_command_with_invalid_input_is_refused(client, payload):
    response = client.post("/api/v1/commands", json=payload)

    assert response.status_code == 422


def test_create_command_with_a_taken_name_reports_a_conflict(client):
    add_command(client)

    response = client.post("/api/v1/commands", json={"name": "greet", "template": "echo again"})

    assert response.status_code == 409


def test_update_command_keeps_the_fields_it_does_not_receive(client):
    created = add_command(client)

    renamed = client.put(f"/api/v1/commands/{created['command_id']}", json={"name": "welcome"})
    retemplated = client.put(f"/api/v1/commands/{created['command_id']}", json={"template": "echo bye"})

    assert renamed.status_code == 200 and renamed.json()["template"] == "echo hello"
    assert retemplated.status_code == 200
    assert retemplated.json()["name"] == "welcome" and retemplated.json()["template"] == "echo bye"


def test_update_command_onto_another_name_reports_a_conflict(client):
    add_command(client, name="first")
    second = add_command(client, name="second")

    response = client.put(f"/api/v1/commands/{second['command_id']}", json={"name": "first"})

    assert response.status_code == 409


def test_update_command_with_an_empty_template_is_refused(client):
    created = add_command(client)

    response = client.put(f"/api/v1/commands/{created['command_id']}", json={"template": "  "})

    assert response.status_code == 422


def test_update_of_a_missing_command_is_not_found(client):
    response = client.put("/api/v1/commands/no-such-command", json={"template": "echo x"})

    assert response.status_code == 404


def test_delete_command_removes_it_and_a_second_delete_is_not_found(client):
    created = add_command(client)

    first = client.delete(f"/api/v1/commands/{created['command_id']}")
    second = client.delete(f"/api/v1/commands/{created['command_id']}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert client.get("/api/v1/commands").json()["commands"] == []


def test_resolve_command_substitutes_a_registered_variable_and_lists_unknown_ones(client):
    client.post("/api/v1/env-vars", json={"name": "DEPLOY_REGION", "value": "eu-west"})
    known = add_command(client, name="where", template="echo ${DEPLOY_REGION}")
    unknown = add_command(client, name="nowhere", template="echo ${NO_SUCH_VARIABLE_ANYWHERE}")

    resolved = client.post(f"/api/v1/commands/{known['command_id']}/resolve")
    unresolved = client.post(f"/api/v1/commands/{unknown['command_id']}/resolve")

    assert resolved.status_code == 200
    assert resolved.json() == {"resolved": "echo eu-west", "unresolved": []}
    assert unresolved.json()["unresolved"] == ["NO_SUCH_VARIABLE_ANYWHERE"]


def test_resolve_command_hides_the_value_of_a_secret_variable(client):
    client.post("/api/v1/env-vars", json={"name": "API_TOKEN", "value": "s3cret-value", "is_secret": True})
    created = add_command(client, name="auth", template="echo ${API_TOKEN}")

    response = client.post(f"/api/v1/commands/{created['command_id']}/resolve")

    assert response.status_code == 200
    assert "s3cret-value" not in response.text


def test_resolve_of_a_missing_command_is_not_found(client):
    response = client.post("/api/v1/commands/no-such-command/resolve")

    assert response.status_code == 404


def test_execute_command_returns_its_output_and_exit_code(client):
    created = add_command(client, template="echo hello")

    response = client.post(f"/api/v1/commands/{created['command_id']}/execute")

    assert response.status_code == 200
    body = response.json()
    assert body["stdout"].strip() == "hello" and body["return_code"] == 0 and body["resolved"] == "echo hello"


def test_execute_command_reports_a_failing_exit_code(client):
    created = add_command(client, template="exit 3")

    response = client.post(f"/api/v1/commands/{created['command_id']}/execute")

    assert response.status_code == 200 and response.json()["return_code"] == 3


def test_execute_command_passes_env_overrides_to_the_process(client):
    created = add_command(client, template="echo $EXTRA_GREETING")

    response = client.post(f"/api/v1/commands/{created['command_id']}/execute",
                           json={"env_overrides": {"EXTRA_GREETING": "hi there"}})

    assert response.status_code == 200 and response.json()["stdout"].strip() == "hi there"


def test_execute_command_with_an_unknown_variable_runs_nothing(client):
    created = add_command(client, template="echo ${NO_SUCH_VARIABLE_ANYWHERE}")

    response = client.post(f"/api/v1/commands/{created['command_id']}/execute")

    assert response.status_code == 422
    assert "unknown_variable" in response.text and "NO_SUCH_VARIABLE_ANYWHERE" in response.text


def test_execute_of_a_missing_command_is_not_found(client):
    response = client.post("/api/v1/commands/no-such-command/execute")

    assert response.status_code == 404


def test_command_routes_are_for_administrators_only(api_client, client, outsider):
    outsider_client = api_client(outsider)
    created = add_command(client)
    command_id = created["command_id"]

    listed = outsider_client.get("/api/v1/commands")
    add = outsider_client.post("/api/v1/commands", json={"name": "sneaky", "template": "echo x"})
    update = outsider_client.put(f"/api/v1/commands/{command_id}", json={"template": "echo changed"})
    delete = outsider_client.delete(f"/api/v1/commands/{command_id}")
    resolve = outsider_client.post(f"/api/v1/commands/{command_id}/resolve")
    execute = outsider_client.post(f"/api/v1/commands/{command_id}/execute")

    assert [r.status_code for r in (listed, add, update, delete, resolve, execute)] == [403] * 6
    assert client.get("/api/v1/commands").json()["commands"][0]["template"] == "echo hello"


def test_command_routes_without_credentials_are_refused(api_client):
    guest_client = api_client()

    response = guest_client.get("/api/v1/commands")

    assert response.status_code == 401
