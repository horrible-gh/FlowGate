"""Environment variables of the system scope (administrators only)."""
import pytest


def add_var(client, name="DEPLOY_REGION", value="eu-west", is_secret=False):
    response = client.post("/api/v1/env-vars", json={"name": name, "value": value, "is_secret": is_secret})
    assert response.status_code == 201, response.text
    return response.json()


def test_create_env_var_returns_the_stored_variable(client):
    created = add_var(client)

    assert created["name"] == "DEPLOY_REGION" and created["value"] == "eu-west" and created["is_secret"] is False
    assert created["var_id"]
    listed = client.get("/api/v1/env-vars").json()
    assert [row["name"] for row in listed["env_vars"]] == ["DEPLOY_REGION"]
    assert "FLOWGATE_SCRATCH" in listed["builtin"]


def test_secret_value_is_hidden_in_the_list_and_readable_through_its_own_route(client):
    created = add_var(client, name="API_TOKEN", value="s3cret-value", is_secret=True)

    listed = client.get("/api/v1/env-vars").json()["env_vars"]
    value = client.get(f"/api/v1/env-vars/{created['var_id']}/value")

    assert created["value"] is None and listed[0]["value"] is None
    assert "s3cret-value" not in client.get("/api/v1/env-vars").text
    assert value.status_code == 200 and value.json() == {"value": "s3cret-value"}


def test_value_of_a_missing_variable_is_not_found(client):
    response = client.get("/api/v1/env-vars/no-such-variable/value")

    assert response.status_code == 404


@pytest.mark.parametrize("name", ["FLOWGATE_TOKEN", "DB_HOST", "__now__", "path", "SECRET_KEY", "AGENT_JOB_ID"])
def test_create_env_var_with_a_reserved_name_is_refused(client, name):
    response = client.post("/api/v1/env-vars", json={"name": name, "value": "x"})

    assert response.status_code == 422
    assert "env_var_name_reserved" in response.text


@pytest.mark.parametrize("payload", [{"name": "1BAD", "value": "x"}, {"name": "has space", "value": "x"},
                                     {"name": "   ", "value": "x"}, {"value": "x"}])
def test_create_env_var_with_an_invalid_name_is_refused(client, payload):
    response = client.post("/api/v1/env-vars", json=payload)

    assert response.status_code == 422


def test_create_env_var_with_a_taken_name_reports_a_conflict(client):
    add_var(client)

    response = client.post("/api/v1/env-vars", json={"name": "DEPLOY_REGION", "value": "other"})

    assert response.status_code == 409


def test_update_env_var_keeps_the_fields_it_does_not_receive(client):
    created = add_var(client, value="eu-west")

    renamed = client.put(f"/api/v1/env-vars/{created['var_id']}", json={"name": "DEPLOY_ZONE"})
    revalued = client.put(f"/api/v1/env-vars/{created['var_id']}", json={"value": "us-east", "is_secret": True})

    assert renamed.status_code == 200
    assert renamed.json()["name"] == "DEPLOY_ZONE" and renamed.json()["value"] == "eu-west"
    assert revalued.status_code == 200
    assert revalued.json()["name"] == "DEPLOY_ZONE" and revalued.json()["is_secret"] is True


def test_update_env_var_onto_another_name_reports_a_conflict(client):
    add_var(client, name="FIRST_VAR")
    second = add_var(client, name="SECOND_VAR")

    response = client.put(f"/api/v1/env-vars/{second['var_id']}", json={"name": "FIRST_VAR"})

    assert response.status_code == 409


def test_update_env_var_to_a_reserved_name_is_refused(client):
    created = add_var(client)

    response = client.put(f"/api/v1/env-vars/{created['var_id']}", json={"name": "FLOWGATE_X"})

    assert response.status_code == 422 and "env_var_name_reserved" in response.text


def test_update_of_a_missing_variable_is_not_found(client):
    response = client.put("/api/v1/env-vars/no-such-variable", json={"value": "x"})

    assert response.status_code == 404


def test_delete_env_var_removes_it_and_a_second_delete_is_not_found(client):
    created = add_var(client)

    first = client.delete(f"/api/v1/env-vars/{created['var_id']}")
    second = client.delete(f"/api/v1/env-vars/{created['var_id']}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert client.get("/api/v1/env-vars").json()["env_vars"] == []


def test_env_var_routes_are_for_administrators_only(api_client, client, outsider):
    outsider_client = api_client(outsider)
    created = add_var(client)
    var_id = created["var_id"]

    listed = outsider_client.get("/api/v1/env-vars")
    value = outsider_client.get(f"/api/v1/env-vars/{var_id}/value")
    add = outsider_client.post("/api/v1/env-vars", json={"name": "SNEAKY", "value": "x"})
    update = outsider_client.put(f"/api/v1/env-vars/{var_id}", json={"value": "changed"})
    delete = outsider_client.delete(f"/api/v1/env-vars/{var_id}")

    assert [r.status_code for r in (listed, value, add, update, delete)] == [403] * 5
    assert client.get(f"/api/v1/env-vars/{var_id}/value").json() == {"value": "eu-west"}


def test_env_var_routes_without_credentials_are_refused(api_client):
    guest_client = api_client()

    response = guest_client.get("/api/v1/env-vars")

    assert response.status_code == 401


def test_env_var_rows_carry_exactly_the_documented_fields_and_the_builtin_names(client):
    add_var(client)

    listed = client.get("/api/v1/env-vars").json()

    assert set(listed["env_vars"][0]) == {"var_id", "name", "value", "is_secret", "created_at", "updated_at"}
    assert {"AGENT_JOB_ID", "FLOWGATE_SCRATCH", "__now__"} <= set(listed["builtin"])


def test_variable_map_prefers_the_system_row_and_a_system_row_without_value_hides_the_user_row(store):
    from flowgate.workspace.project.repository import env_vars

    env_vars.create({"kind": "user", "name": "MAPPED", "value": "user-value"})
    env_vars.create({"kind": "system", "name": "MAPPED", "value": "system-value"})
    env_vars.create({"kind": "user", "name": "HIDDEN", "value": "user-value"})
    env_vars.create({"kind": "system", "name": "HIDDEN", "value": None})

    mapping = env_vars.get_all_as_map()

    assert mapping["MAPPED"] == "system-value" and "HIDDEN" not in mapping


def test_secret_values_lists_only_the_non_empty_secrets(store):
    from flowgate.workspace.project.repository import env_vars

    env_vars.create({"name": "SECRET_ONE", "value": "s1", "is_secret": True})
    env_vars.create({"name": "SECRET_EMPTY", "value": "", "is_secret": True})
    env_vars.create({"name": "PLAIN_ONE", "value": "p1", "is_secret": False})

    assert env_vars.secret_values() == ["s1"]
