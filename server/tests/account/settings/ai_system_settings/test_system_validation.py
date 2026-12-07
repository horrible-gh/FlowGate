"""PUT /api/v1/system/ai-settings: every refusal of a provider row, with the stored list left as it was."""
import pytest


def cli_row(name="Review CLI", **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def api_row(name="Hosted", **extra):
    return {"name": name, "exec_type": "api", "kind": "custom", "api_model": "gpt-x", **extra}


def reasons(response):
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


@pytest.fixture
def stored(client):
    """One saved row, so that every refusal can show the list did not change."""
    return client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Stored")]}).json()


def unchanged(client, stored):
    after = client.get("/api/v1/system/ai-settings").json()
    return after["providers"] == stored["providers"] and after["default_provider_id"] == stored["default_provider_id"]


def test_every_error_is_reported_at_once_with_the_row_it_belongs_to(client, stored):
    rows = [{"name": "", "exec_type": "cli", "kind": "custom", "cli_command": "x"},
            {"name": "B", "exec_type": "robot"},
            {"name": "C", "exec_type": "cli", "kind": "nope", "cli_command": "x"}]

    response = client.put("/api/v1/system/ai-settings", json={"providers": rows})

    assert response.status_code == 422
    assert reasons(response) == {(0, "name", "required"), (1, "exec_type", "unknown_exec_type"), (2, "kind", "unknown_kind")}
    assert unchanged(client, stored)


def test_a_duplicate_name_is_refused_whatever_its_case(client, stored):
    response = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Same"), cli_row("same")]})

    assert response.status_code == 422 and reasons(response) == {(1, "name", "duplicate_name")}
    assert unchanged(client, stored)


@pytest.mark.parametrize("row, expected", [
    ({"name": "A", "exec_type": "cli", "kind": "custom"}, (0, "cli_command", "required_for_cli")),
    (cli_row("A", cli_command="   "), (0, "cli_command", "required_for_cli")),
    (cli_row("A", kind="openai"), (0, "kind", "unknown_kind")),
    ({"name": "A", "exec_type": "api", "kind": "openai"}, (0, "api_model", "required_for_api")),
    (api_row("A", kind="gemini"), (0, "kind", "unknown_kind")),
    (cli_row("A", project_access="everyone"), (0, "project_access", "unknown_project_access")),
    (cli_row("A", exec_location="moon"), (0, "exec_location", "unknown_exec_location")),
])
def test_a_provider_that_cannot_run_is_refused(client, stored, row, expected):
    response = client.put("/api/v1/system/ai-settings", json={"providers": [row]})

    assert response.status_code == 422 and expected in reasons(response)
    assert unchanged(client, stored)


@pytest.mark.parametrize("address", [
    "https://api.anthropic.com", "https://generativelanguage.googleapis.com/v1beta/openai",
    "http://127.0.0.1:11434/v1", "",
])
def test_an_api_address_over_http_or_blank_is_accepted(client, address):
    response = client.put("/api/v1/system/ai-settings", json={"providers": [api_row(api_base_url=address)]})

    assert response.status_code == 200
    assert client.get("/api/v1/system/ai-settings").json()["providers"][0]["name"] == "Hosted"


@pytest.mark.parametrize("address", [
    "api.openai.com/v1", "ftp://example.test", "https://", "http://exa mple.test",
    "https://user@example.test", "https://example.test/v1?x=1", "https://example.test/v1#top", "https://example.test:99999",
])
def test_an_api_address_the_transport_cannot_call_is_refused(client, stored, address):
    response = client.put("/api/v1/system/ai-settings", json={"providers": [api_row(api_base_url=address)]})

    assert response.status_code == 422 and (0, "api_base_url", "invalid_url") in reasons(response)
    assert unchanged(client, stored)


@pytest.mark.parametrize("default", [{"default_provider_index": 5}, {"default_provider_index": -1},
                                     {"default_provider_id": "aip_zzzzzz"}])
def test_a_default_that_names_no_row_is_refused(client, stored, default):
    field = next(iter(default))

    response = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row()], **default})

    assert response.status_code == 422 and reasons(response) == {(None, field, "bad_default")}
    assert unchanged(client, stored)


def test_a_save_without_providers_is_refused(client, stored):
    response = client.put("/api/v1/system/ai-settings", json={})

    assert response.status_code == 422 and reasons(response) == {(None, "providers", "required")}
    assert unchanged(client, stored)


@pytest.mark.parametrize("field, limit, make_row", [
    ("name", 100, cli_row),
    ("cli_command", 4000, cli_row),
    ("api_model", 200, api_row),
    ("api_base_url", 500, api_row),
    ("api_key", 1000, api_row),
])
def test_a_field_may_be_as_long_as_its_limit_and_no_longer(client, field, limit, make_row):
    def value(length):
        return "https://h.test/" + "x" * (length - 15) if field == "api_base_url" else "x" * length

    assert client.put("/api/v1/system/ai-settings", json={"providers": [make_row(**{field: value(limit)})]}).status_code == 200
    before = client.get("/api/v1/system/ai-settings").json()["providers"]

    over = client.put("/api/v1/system/ai-settings", json={"providers": [make_row(**{field: value(limit + 1)})]})

    assert over.status_code == 422 and reasons(over) == {(0, field, "too_long")}
    assert client.get("/api/v1/system/ai-settings").json()["providers"] == before


def test_a_long_sandboxed_command_is_stored_whole(client):
    command = "claude --model claude-opus-4-8 -p - # " + "x" * 490

    saved = client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Sandbox", kind="claude", cli_command=command)]})

    assert len(command) > 500 and saved.status_code == 200
    assert saved.json()["providers"][0]["cli_command"] == command
    assert client.get("/api/v1/system/ai-settings").json()["providers"][0]["cli_command"] == command


def test_three_hundred_rows_are_the_most_a_list_may_hold(client, stored):
    rows = [cli_row(f"AI {number}") for number in range(301)]

    response = client.put("/api/v1/system/ai-settings", json={"providers": rows})

    assert response.status_code == 422 and reasons(response) == {(None, "providers", "too_many")}
    assert unchanged(client, stored)
    assert client.put("/api/v1/system/ai-settings", json={"providers": rows[:300]}).status_code == 200
