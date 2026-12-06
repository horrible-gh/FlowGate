"""POST .../test-provider (system, project, own): the answers given before any outbound call or process start.

A successful connection test needs a real command or a public API and is not run here.
"""
import pytest

from testkit import seed


def cli_row(name, **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def api_row(name, **extra):
    return {"name": name, "exec_type": "api", "kind": "openai", "api_model": "gpt-x", **extra}


def own_api(name, **extra):
    return {"name": name, "exec_type": "api", "kind": "custom", "api_model": "m", "api_base_url": "https://8.8.8.8/v1", **extra}


def skipped(response, reason):
    body = response.json()
    return response.status_code == 200 and body["ok"] is True and body["status"] == "skipped" and body["reason"] == reason \
        and body["launched"] is False


def test_a_user_without_the_system_right_cannot_run_the_system_test(user_client):
    response = user_client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "cli", "kind": "custom", "cli_command": "echo hi"})

    assert response.status_code == 403


def test_the_system_test_requires_signing_in(anon_client):
    assert anon_client.post("/api/v1/system/ai-settings/test-provider", json={}).status_code == 401


def test_a_form_of_the_wrong_shape_is_refused_before_anything_runs(client):
    response = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": ["cli"]})

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_a_remote_cli_form_is_refused_and_never_launched_on_this_host(client):
    form = {"exec_type": "cli", "kind": "custom", "cli_command": "echo hi", "exec_location": "remote"}

    response = client.post("/api/v1/system/ai-settings/test-provider", json=form)

    assert skipped(response, "remote_cli_unsupported")
    assert response.json()["exit_code"] is None and response.json()["stdout_tail"] == ""


@pytest.mark.parametrize("form", [{}, {"exec_type": "cli", "cli_command": ""}, {"exec_type": "cli", "kind": "claude", "cli_command": "   "}])
def test_a_form_without_a_command_is_skipped(client, form):
    response = client.post("/api/v1/system/ai-settings/test-provider", json=form)

    assert skipped(response, "required_for_cli")


def test_an_api_form_without_a_saved_connection_is_skipped(client):
    response = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "api", "kind": "openai"})

    assert skipped(response, "not_cli")


def test_a_saved_api_connection_that_cannot_be_called_is_skipped_with_its_reason(client):
    rows = [cli_row("Cli"), api_row("Off", enabled=False, api_key="sk-secret-1234"), api_row("No key")]
    cli, off, no_key = client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()["providers"]

    unknown = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "api", "provider_id": "no-such-ai"})
    disabled = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "api", "provider_id": off["id"]})
    keyless = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "api", "provider_id": no_key["id"]})
    not_api = client.post("/api/v1/system/ai-settings/test-provider", json={"exec_type": "api", "provider_id": cli["id"]})

    assert skipped(unknown, "provider_not_found") and skipped(disabled, "provider_disabled")
    assert skipped(keyless, "provider_unavailable") and skipped(not_api, "not_api")
    assert "sk-secret" not in disabled.text


def test_a_project_editor_can_no_longer_run_a_test_on_the_server(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/ai-settings/test-provider",
                           json={"exec_type": "cli", "kind": "custom", "cli_command": "echo hi"})

    assert response.status_code == 409 and response.json()["detail"] == {"code": "project_owned_ai_retired"}


def test_a_project_stranger_cannot_run_the_project_test(user_client, project):
    response = user_client.post(f"/api/v1/projects/{project['project_id']}/ai-settings/test-provider", json={})

    assert response.status_code == 403


def test_the_project_test_requires_signing_in(anon_client, project):
    assert anon_client.post(f"/api/v1/projects/{project['project_id']}/ai-settings/test-provider", json={}).status_code == 401


def test_a_project_test_form_of_the_wrong_shape_is_refused(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/ai-settings/test-provider", json={"exec_type": ["cli"]})

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_the_own_test_requires_signing_in(anon_client):
    assert anon_client.post("/api/v1/me/ai-providers/aip_nothin/test-provider").status_code == 401


def test_an_own_connection_that_does_not_exist_is_skipped(user_client):
    response = user_client.post("/api/v1/me/ai-providers/no-such-ai/test-provider")

    assert skipped(response, "provider_unavailable")


def test_the_connection_of_somebody_else_and_a_system_ai_are_never_tried(user_client, client, api_client):
    stranger = api_client(seed.users.create_user())
    foreign = stranger.put("/api/v1/me/ai-providers", json={"providers": [own_api("Foreign", api_key="sk-secret-1234")]}).json()["providers"][0]
    shared = client.put("/api/v1/system/ai-settings", json={"providers": [api_row("Shared", api_key="sk-secret-5678")]}).json()["providers"][0]

    other = user_client.post(f"/api/v1/me/ai-providers/{foreign['id']}/test-provider")
    system = user_client.post(f"/api/v1/me/ai-providers/{shared['id']}/test-provider")

    assert skipped(other, "provider_unavailable") and skipped(system, "provider_unavailable")
    assert "sk-secret" not in other.text + system.text


def test_an_own_local_cli_is_never_started_on_this_server(user_client):
    own = user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]

    response = user_client.post(f"/api/v1/me/ai-providers/{own['id']}/test-provider")

    assert skipped(response, "provider_unavailable")


def test_an_own_api_connection_without_a_key_is_skipped(user_client):
    own = user_client.put("/api/v1/me/ai-providers", json={"providers": [own_api("Mine")]}).json()["providers"][0]

    response = user_client.post(f"/api/v1/me/ai-providers/{own['id']}/test-provider")

    assert skipped(response, "api_key_not_set")
