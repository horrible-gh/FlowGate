"""PUT/GET /api/v1/system/ai-settings and GET /api/v1/system/ai-providers: the system AI list an administrator saves."""
import pytest


def cli_row(name="Review CLI", **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def api_row(name="Hosted", **extra):
    return {"name": name, "exec_type": "api", "kind": "openai", "api_model": "gpt-x",
            "api_base_url": "https://api.example.test/v1", **extra}


def reasons(response):
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


def listed(client):
    return client.get("/api/v1/system/ai-settings").json()["providers"]


def test_the_system_settings_start_empty_and_carry_the_catalog(client):
    response = client.get("/api/v1/system/ai-settings")

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["providers"] == [] and body["default_provider_id"] is None
    assert body["updated_at"] is None
    assert body["catalog"]["exec_types"] == ["cli", "api"]
    assert body["catalog"]["kinds"]["cli"] == ["claude", "copilot", "codex", "gemini", "custom"]
    assert body["catalog"]["kinds"]["api"] == ["claude", "openai", "custom"]
    assert "execution_policy" in body


def test_an_administrator_saves_the_system_list_and_the_default(client):
    response = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("First"), api_row("Second")],
                                                              "default_provider_index": 1})

    body = response.json()
    assert response.status_code == 200
    assert [row["name"] for row in body["providers"]] == ["First", "Second"]
    ids = [row["id"] for row in body["providers"]]
    assert all(i.startswith("aip_") and len(i) == 10 for i in ids) and len(set(ids)) == 2
    assert body["default_provider_id"] == ids[1] and body["updated_at"]
    assert client.get("/api/v1/system/ai-settings").json()["default_provider_id"] == ids[1]


def test_without_a_default_the_first_enabled_row_becomes_the_default(client):
    rows = [cli_row("Off", enabled=False), cli_row("On")]

    body = client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()

    assert body["default_provider_id"] == body["providers"][1]["id"]


def test_the_default_can_be_named_by_the_id_of_a_row_that_is_quoted(client):
    first, second = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("A"), cli_row("B")]}).json()["providers"]

    body = client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("A"), "id": first["id"]}, {**cli_row("B"), "id": second["id"]}],
                                                          "default_provider_id": second["id"]}).json()

    assert body["default_provider_id"] == second["id"]


def test_saving_again_replaces_the_list_and_keeps_the_id_of_a_row_that_is_quoted(client):
    first, dropped = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("First"), cli_row("Dropped")]}).json()["providers"]

    second = client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("Renamed"), "id": first["id"]}]}).json()

    assert [(row["id"], row["name"]) for row in second["providers"]] == [(first["id"], "Renamed")]
    assert [row["id"] for row in listed(client)] == [first["id"]] and dropped["id"] not in str(listed(client))


def test_reordering_the_rows_keeps_their_ids_and_changes_the_fallback_order(client):
    first, second = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("A"), cli_row("B")]}).json()["providers"]

    body = client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("B"), "id": second["id"]}, {**cli_row("A"), "id": first["id"]}]}).json()

    assert [row["id"] for row in body["providers"]] == [second["id"], first["id"]]
    assert [row["id"] for row in listed(client)] == [second["id"], first["id"]]


def test_an_api_key_is_never_returned_only_a_hint(client):
    saved = client.put("/api/v1/system/ai-settings", json={"providers": [api_row(api_key="sk-secret-1234"), cli_row()]}).json()["providers"]

    assert saved[0]["api_key_set"] is True and saved[0]["api_key_hint"] == "1234" and saved[1]["api_key_set"] is False
    assert "api_key" not in saved[0] and "sk-secret" not in client.get("/api/v1/system/ai-settings").text


def test_an_api_key_is_kept_when_omitted_replaced_by_a_value_and_deleted_by_an_empty_string(client):
    row = client.put("/api/v1/system/ai-settings", json={"providers": [api_row(api_key="sk-old-AAAA")]}).json()["providers"][0]
    steps = []

    for key in (None, "sk-new-BBBB", ""):
        body = {"providers": [{**api_row(), "id": row["id"], **({} if key is None else {"api_key": key})}]}
        saved = client.put("/api/v1/system/ai-settings", json=body).json()["providers"][0]
        steps.append((saved["api_key_set"], saved["api_key_hint"]))

    assert steps == [(True, "AAAA"), (True, "BBBB"), (False, None)]
    assert listed(client)[0]["api_key_set"] is False


@pytest.mark.parametrize("kind, base_url, expected", [
    ("claude", None, "https://api.anthropic.com"),
    ("openai", "", "https://api.openai.com/v1"),
    ("custom", None, None),
])
def test_a_blank_api_address_falls_back_to_the_default_of_its_kind(client, kind, base_url, expected):
    row = api_row(kind=kind, api_base_url=base_url)

    saved = client.put("/api/v1/system/ai-settings", json={"providers": [row]}).json()["providers"][0]

    assert saved["api_base_url"] == expected


def test_deleting_the_default_moves_it_on_and_clears_the_choice_of_a_user_who_picked_it(client, user_client):
    first, second = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("One"), cli_row("Two")]}).json()["providers"]
    user_client.put("/api/v1/me/ai-default", json={"provider_id": first["id"]})

    after = client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("Two"), "id": second["id"]}]}).json()

    assert after["default_provider_id"] == second["id"]
    assert user_client.get("/api/v1/me/ai-providers").json()["default_provider_id"] is None
    emptied = client.put("/api/v1/system/ai-settings", json={"providers": []}).json()
    assert emptied["providers"] == [] and emptied["default_provider_id"] is None


def test_an_id_that_belongs_to_a_user_is_saved_as_a_new_system_row(client, user_client):
    mine = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]

    saved = client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("Shared"), "id": mine["id"]}]}).json()["providers"][0]

    assert saved["id"] != mine["id"]
    assert [row["name"] for row in user_client.get("/api/v1/me/ai-providers").json()["providers"]] == ["Mine"]


@pytest.mark.parametrize("count", [21, 300])
def test_a_long_list_round_trips_and_a_row_in_the_middle_can_be_removed(client, count):
    rows = [cli_row(f"AI {number}") for number in range(count)]
    saved = client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()["providers"]
    assert len(saved) == count and len(listed(client)) == count
    kept = saved[:count // 2] + saved[count // 2 + 1:]

    after = client.put("/api/v1/system/ai-settings", json={"providers": kept}).json()["providers"]

    assert [row["id"] for row in after] == [row["id"] for row in kept]
    assert [row["id"] for row in listed(client)] == [row["id"] for row in kept]


@pytest.mark.parametrize("row, reason", [
    (cli_row("R", exec_location="remote"), "required_for_remote_cli"),
    (api_row("R", exec_location="remote"), "required_for_remote_api"),
    (cli_row("R", exec_location="remote", target_agent_id="agt_missing"), "invalid_target_agent"),
])
def test_a_remote_row_needs_a_target_agent_that_exists_and_nothing_is_saved_otherwise(client, row, reason):
    kept = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Local")]}).json()["providers"]

    response = client.put("/api/v1/system/ai-settings", json={"providers": [row]})

    assert response.status_code == 422 and reasons(response) == {(0, "target_agent_id", reason)}
    assert listed(client) == kept


def test_a_refused_save_leaves_the_stored_list_as_it_was(client):
    kept = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("One"), cli_row("Two")]}).json()

    response = client.put("/api/v1/system/ai-settings", json={"providers": [{**kept["providers"][0], "cli_command": " "}, cli_row("Three")],
                                                              "default_provider_index": 1})

    assert response.status_code == 422 and (0, "cli_command", "required_for_cli") in reasons(response)
    after = client.get("/api/v1/system/ai-settings").json()
    assert (after["providers"], after["default_provider_id"], after["updated_at"]) == \
        (kept["providers"], kept["default_provider_id"], kept["updated_at"])


@pytest.mark.parametrize("body", [{"providers": "none"}, {"providers": [{"name": 5}]}, {"providers": [], "default_provider_index": "first"}])
def test_a_body_of_the_wrong_shape_is_refused_before_any_check(client, body):
    response = client.put("/api/v1/system/ai-settings", json=body)

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)
    assert listed(client) == []


def test_a_user_without_the_system_right_cannot_read_or_save_the_system_list(user_client, client):
    assert user_client.get("/api/v1/system/ai-settings").status_code == 403
    assert user_client.put("/api/v1/system/ai-settings", json={"providers": [cli_row()]}).status_code == 403
    assert listed(client) == []


def test_the_system_list_requires_signing_in(anon_client):
    assert anon_client.get("/api/v1/system/ai-settings").status_code == 401
    assert anon_client.put("/api/v1/system/ai-settings", json={"providers": []}).status_code == 401


def test_every_signed_in_user_sees_the_system_ai_without_its_command(client, user_client):
    client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Shared"), api_row("Hosted", api_key="sk-secret-1234")]})

    response = user_client.get("/api/v1/system/ai-providers")

    rows = response.json()["providers"]
    assert response.status_code == 200 and [row["name"] for row in rows] == ["Shared", "Hosted"]
    assert all(not {"cli_command", "api_base_url", "api_key_hint"} & set(row) for row in rows)
    assert response.json()["default_provider_id"] == rows[0]["id"]


def test_the_visible_system_list_requires_signing_in(anon_client):
    assert anon_client.get("/api/v1/system/ai-providers").status_code == 401
