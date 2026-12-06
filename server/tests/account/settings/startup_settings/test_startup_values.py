"""System > Server start settings: the values saved for the next start.

The start-up environment file is redirected into the test's folder (``startup_file``), so a valid save is exercised
without touching the host's file. A restart itself cannot be exercised: it ends the server process.
"""
import socket

import pytest

from testkit import seed

DEFAULTS = {"port": "8089", "bind_host": "0.0.0.0", "node_id": "", "storage_dir": None, "voice_dir": "",
            "design_reopen_dir": "", "cli_env_passthrough": "", "dependency_pin_policy": "warn", "db_log": "false"}
SECRET_KEYS = ["agent_pepper", "token_pepper", "ai_encrypt_key", "git_encrypt_key", "totp_encrypt_key",
               "ai_evaluation_hmac_key"]


def items(response):
    return {item["key"]: item for item in response.json()["items"]}


def test_the_screen_lists_the_values_the_keys_and_the_restart_state(client, startup_file):
    response = client.get("/api/v1/system/startup-settings")

    body = response.json()
    assert response.status_code == 200
    assert {"items", "keys", "pending_count", "restart_supported", "interrupted", "agent_count"} <= set(body)
    assert list(items(response)) == list(DEFAULTS)
    assert {key: item["default"] for key, item in items(response).items()} == DEFAULTS
    assert [key["key"] for key in body["keys"]] == SECRET_KEYS
    assert all(set(key) == {"key", "set", "pending"} for key in body["keys"])
    assert body["pending_count"] == 0 and body["restart_supported"] is False
    assert set(body["interrupted"]) == {"ai_runs", "self_checks"} and isinstance(body["agent_count"], int)


def test_a_service_manager_makes_a_restart_possible(client, startup_file, set_env):
    set_env("FLOWGATE_SERVICE_MANAGED", "1")

    assert client.get("/api/v1/system/startup-settings").json()["restart_supported"] is True


def test_a_container_keeps_port_host_and_data_folder_out_of_the_screen(client, container_host):
    response = client.get("/api/v1/system/startup-settings")

    assert not ({"port", "bind_host", "storage_dir"} & set(items(response))) and "node_id" in items(response)
    refused = client.patch("/api/v1/system/startup-settings", json={"updates": {"port": 8090}})
    assert refused.status_code == 422
    assert refused.json()["detail"] == {"code": "startup_setting_invalid", "key": "port", "reason": "unknown_key"}


def test_a_valid_save_is_written_for_the_next_start_and_reported_as_pending(client, startup_file, tmp_path, set_env):
    set_env("FLOWGATE_NODE_ID", "node-a")
    set_env("FLOWGATE_VOICE_DIR", None)
    set_env("FLOWGATE_CLI_ENV_PASSTHROUGH", None)
    voice = tmp_path / "voice"

    response = client.patch("/api/v1/system/startup-settings", json={"updates": {
        "node_id": "node-b", "voice_dir": str(voice), "cli_env_passthrough": "PATH, LANG"}})

    assert response.status_code == 200
    view = items(response)
    assert view["node_id"] == {"key": "node_id", "kind": "node", "applied": "node-a", "value": "node-b",
                               "pending": True, "default": ""}
    assert view["voice_dir"]["pending"] is True and view["cli_env_passthrough"]["value"] == "PATH, LANG"
    assert view["port"]["pending"] is False and response.json()["pending_count"] == 3
    saved = startup_file.read_text(encoding="utf-8")
    assert "FLOWGATE_NODE_ID=node-b" in saved and "FLOWGATE_CLI_ENV_PASSTHROUGH=PATH,LANG" in saved
    assert voice.is_dir()
    assert items(client.get("/api/v1/system/startup-settings"))["node_id"]["pending"] is True


def test_saving_the_value_that_already_applies_clears_the_pending_mark(client, startup_file, set_env):
    set_env("FLOWGATE_NODE_ID", "node-a")
    client.patch("/api/v1/system/startup-settings", json={"updates": {"node_id": "node-b", "dependency_pin_policy": "off"}})

    response = client.patch("/api/v1/system/startup-settings", json={"updates": {"node_id": "node-a"}})

    assert response.status_code == 200
    assert items(response)["node_id"]["pending"] is False and items(response)["dependency_pin_policy"]["pending"] is True
    assert response.json()["pending_count"] == 1


def test_every_reset_default_of_the_screen_is_accepted(client, startup_file):
    defaults = {key: item["default"] for key, item in items(client.get("/api/v1/system/startup-settings")).items()
                if item["default"] is not None and key != "port"}

    response = client.patch("/api/v1/system/startup-settings", json={"updates": defaults})

    assert response.status_code == 200 and set(defaults) == set(DEFAULTS) - {"port", "storage_dir"}


@pytest.mark.parametrize("key, value, reason", [
    ("port", 0, "port_out_of_range"),
    ("port", 70000, "port_out_of_range"),
    ("port", "http", "port_out_of_range"),
    ("bind_host", "bad host!", "host_invalid"),
    ("bind_host", "", "host_invalid"),
    ("node_id", "no spaces allowed", "node_id_invalid"),
    ("cli_env_passthrough", "1BAD", "env_name_invalid"),
    ("dependency_pin_policy", "sometimes", "policy_invalid"),
    ("db_log", "perhaps", "not_boolean"),
    ("storage_dir", "relative/dir", "dir_not_absolute"),
    ("storage_dir", "", "dir_required"),
    ("voice_dir", "relative/dir", "dir_not_absolute"),
    ("no_such_key", 1, "unknown_key"),
])
def test_an_invalid_value_is_refused_with_the_key_and_the_reason_and_nothing_is_written(client, startup_file, key, value, reason):
    response = client.patch("/api/v1/system/startup-settings", json={"updates": {key: value}})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": key, "reason": reason}
    assert not startup_file.exists()


def test_nothing_is_written_when_one_value_among_several_is_wrong(client, startup_file):
    response = client.patch("/api/v1/system/startup-settings", json={"updates": {"node_id": "node-b", "port": 0}})

    assert response.status_code == 422 and response.json()["detail"]["key"] == "port"
    assert not startup_file.exists()
    assert items(client.get("/api/v1/system/startup-settings"))["node_id"]["pending"] is False


def test_a_folder_that_cannot_be_made_is_refused(client, startup_file, tmp_path):
    plain = tmp_path / "plain-file"
    plain.write_text("x", encoding="utf-8")

    response = client.patch("/api/v1/system/startup-settings", json={"updates": {"voice_dir": str(plain / "sub")}})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "voice_dir", "reason": "dir_not_writable"}
    assert not startup_file.exists()


def test_a_port_that_is_already_in_use_is_refused(client, startup_file, set_env):
    set_env("FLOWGATE_PORT", None)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]

        response = client.patch("/api/v1/system/startup-settings", json={"updates": {"bind_host": "127.0.0.1", "port": port}})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "port", "reason": "port_in_use"}
    assert not startup_file.exists()


def test_a_start_up_file_that_cannot_be_written_fails_the_save(client, unwritable_startup_file):
    response = client.patch("/api/v1/system/startup-settings", json={"updates": {"node_id": "node-b"}})

    assert response.status_code == 500
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "node_id", "reason": "file_not_writable"}


def test_a_body_without_updates_is_refused(client, startup_file):
    assert client.patch("/api/v1/system/startup-settings", json={}).status_code == 422
    assert client.patch("/api/v1/system/startup-settings", json={"updates": "node_id"}).status_code == 422


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_read_or_change_the_start_settings(api_client, startup_file, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))

    assert outsider.get("/api/v1/system/startup-settings").status_code == 403
    assert outsider.patch("/api/v1/system/startup-settings", json={"updates": {"db_log": True}}).status_code == 403
    assert not startup_file.exists()


def test_the_start_settings_require_signing_in(anon_client, api_client, startup_file):
    assert anon_client.get("/api/v1/system/startup-settings").status_code == 401
    assert anon_client.patch("/api/v1/system/startup-settings", json={"updates": {"db_log": True}}).status_code == 401
    assert api_client(token="not-a-token").get("/api/v1/system/startup-settings").status_code == 401
