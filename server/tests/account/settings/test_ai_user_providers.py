"""AI providers: a user's own list (/me/ai-providers) and the default AI (/me/ai-default)."""
import pytest


def cli_row(name="Review CLI", **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def api_row(name="Local", **extra):
    return {"name": name, "exec_type": "api", "kind": "openai", "api_model": "m", "api_base_url": "https://8.8.8.8/v1", **extra}


def reasons(response):
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


def mine(client):
    return client.get("/api/v1/me/ai-providers").json()


def test_a_user_starts_without_own_ai(user_client):
    response = user_client.get("/api/v1/me/ai-providers")

    body = response.json()
    assert response.status_code == 200
    assert body["providers"] == [] and body["default_provider_id"] is None and body["system_default_provider_id"] is None
    assert body["updated_at"] is None and body["catalog"]["exec_types"] == ["cli", "api"]


def test_a_user_saves_own_ai_and_nobody_else_sees_it(user_client, client):
    saved = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine"), api_row("Mine API", api_key="sk-secret-1234")]})

    rows = saved.json()["providers"]
    assert saved.status_code == 200 and [row["name"] for row in rows] == ["Mine", "Mine API"]
    assert rows[1]["api_key_set"] is True and rows[1]["api_key_hint"] == "1234" and "api_key" not in rows[1]
    assert [row["name"] for row in mine(user_client)["providers"]] == ["Mine", "Mine API"]
    assert client.get("/api/v1/me/ai-providers").json()["providers"] == []
    assert client.get("/api/v1/system/ai-providers").json()["providers"] == []


def test_an_id_that_belongs_to_somebody_else_is_saved_as_a_new_row(user_client, client):
    other = client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Admin AI")]}).json()["providers"][0]

    saved = user_client.put("/api/v1/me/ai-providers", json={"providers": [{**cli_row("Copy"), "id": other["id"]}]}).json()["providers"][0]

    assert saved["id"] != other["id"]
    assert [row["name"] for row in mine(client)["providers"]] == ["Admin AI"]


def test_an_id_that_belongs_to_the_system_list_is_saved_as_a_new_row(user_client, client):
    shared = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Shared")]}).json()["providers"][0]

    saved = user_client.put("/api/v1/me/ai-providers", json={"providers": [{**cli_row("Copy"), "id": shared["id"]}]}).json()["providers"][0]

    assert saved["id"] != shared["id"]
    assert [row["name"] for row in client.get("/api/v1/system/ai-settings").json()["providers"]] == ["Shared"]


@pytest.mark.parametrize("count", [21, 300])
def test_a_long_list_round_trips_and_removing_a_row_leaves_other_users_alone(user_client, client, count):
    other = client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Other")]}).json()["providers"]
    saved = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row(f"AI {n}") for n in range(count)]}).json()["providers"]
    kept = saved[:count // 2] + saved[count // 2 + 1:]

    after = user_client.put("/api/v1/me/ai-providers", json={"providers": kept}).json()["providers"]

    assert len(saved) == count and [row["id"] for row in after] == [row["id"] for row in kept]
    assert [row["id"] for row in mine(user_client)["providers"]] == [row["id"] for row in kept]
    assert mine(client)["providers"] == other


def test_own_ai_is_validated_like_the_system_list_and_nothing_is_saved(user_client):
    user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Kept")]})
    rows = [{"name": "", "exec_type": "cli", "kind": "custom", "cli_command": "x"}, {"name": "B", "exec_type": "robot"},
            cli_row("Same"), cli_row("same")]

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": rows})

    assert response.status_code == 422
    assert reasons(response) == {(0, "name", "required"), (1, "exec_type", "unknown_exec_type"), (3, "name", "duplicate_name")}
    assert [row["name"] for row in mine(user_client)["providers"]] == ["Kept"]


def test_three_hundred_own_rows_are_the_most_a_list_may_hold(user_client):
    user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Kept")]})

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row(f"AI {n}") for n in range(301)]})

    assert response.status_code == 422 and reasons(response) == {(None, "providers", "too_many")}
    assert [row["name"] for row in mine(user_client)["providers"]] == ["Kept"]


@pytest.mark.parametrize("address", ["http://127.0.0.1:9/v1", "http://localhost/v1", "http://10.0.0.5/v1", "http://[::1]/v1"])
def test_a_personal_api_address_that_points_into_a_private_network_is_refused(user_client, address):
    user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Kept")]})

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": [api_row(api_base_url=address)]})

    assert response.status_code == 422 and reasons(response) == {(0, "api_base_url", "private_address")}
    assert [row["name"] for row in mine(user_client)["providers"]] == ["Kept"]


def test_a_personal_api_address_on_the_public_internet_is_saved(user_client):
    response = user_client.put("/api/v1/me/ai-providers", json={"providers": [api_row()]})

    assert response.status_code == 200 and response.json()["providers"][0]["api_base_url"] == "https://8.8.8.8/v1"


@pytest.mark.parametrize("row, reason", [
    (cli_row("R", exec_location="remote"), "required_for_remote_cli"),
    (api_row("R", exec_location="remote"), "required_for_remote_api"),
    (cli_row("R", exec_location="remote", target_agent_id="agt_missing"), "invalid_target_agent"),
])
def test_a_remote_row_needs_an_agent_of_the_user_and_nothing_is_saved_otherwise(user_client, row, reason):
    user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Kept")]})

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": [row]})

    assert response.status_code == 422 and reasons(response) == {(0, "target_agent_id", reason)}
    assert [row["name"] for row in mine(user_client)["providers"]] == ["Kept"]


@pytest.mark.parametrize("body", [{"providers": "none"}, {"providers": [{"enabled": "maybe"}]}])
def test_a_body_of_the_wrong_shape_is_refused_before_any_check(user_client, body):
    response = user_client.put("/api/v1/me/ai-providers", json=body)

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_a_save_without_providers_is_refused(user_client):
    response = user_client.put("/api/v1/me/ai-providers", json={})

    assert response.status_code == 422 and reasons(response) == {(None, "providers", "required")}


def test_own_ai_routes_require_signing_in(anon_client):
    assert anon_client.get("/api/v1/me/ai-providers").status_code == 401
    assert anon_client.put("/api/v1/me/ai-providers", json={"providers": []}).status_code == 401


def test_a_user_picks_and_clears_a_default(user_client):
    own = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]

    picked = user_client.put("/api/v1/me/ai-default", json={"provider_id": own["id"]})
    after_pick = mine(user_client)["default_provider_id"]
    cleared = user_client.put("/api/v1/me/ai-default", json={"provider_id": None})

    assert picked.status_code == 200 and picked.json()["default_provider_id"] == own["id"] and after_pick == own["id"]
    assert cleared.status_code == 200 and cleared.json()["default_provider_id"] is None
    assert mine(user_client)["default_provider_id"] is None


def test_a_user_may_pick_a_system_ai_as_default(client, user_client):
    shared = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Shared")]}).json()["providers"][0]

    response = user_client.put("/api/v1/me/ai-default", json={"provider_id": shared["id"]})

    assert response.status_code == 200 and response.json()["default_provider_id"] == shared["id"]
    assert mine(user_client)["system_default_provider_id"] == shared["id"]


def test_a_default_that_is_not_selectable_is_refused_and_the_old_one_stays(user_client, client):
    own = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]
    user_client.put("/api/v1/me/ai-default", json={"provider_id": own["id"]})
    foreign = client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Admin AI")]}).json()["providers"][0]

    for provider_id in ("no-such-ai", foreign["id"]):
        response = user_client.put("/api/v1/me/ai-default", json={"provider_id": provider_id})
        assert response.status_code == 422 and reasons(response) == {(None, "default_provider_id", "bad_default")}
    assert mine(user_client)["default_provider_id"] == own["id"]


def test_removing_the_own_ai_that_is_the_default_clears_the_default(user_client):
    own = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]
    user_client.put("/api/v1/me/ai-default", json={"provider_id": own["id"]})

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": []})

    assert response.status_code == 200 and response.json()["default_provider_id"] is None
    assert mine(user_client)["default_provider_id"] is None


def test_a_default_of_the_wrong_type_is_refused(user_client):
    response = user_client.put("/api/v1/me/ai-default", json={"provider_id": ["x"]})

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_the_default_requires_signing_in(anon_client):
    assert anon_client.put("/api/v1/me/ai-default", json={"provider_id": None}).status_code == 401
