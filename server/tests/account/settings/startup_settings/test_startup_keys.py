"""System > Server start settings: replacing keys, and the restart route.

Keys are saved for the next start and never returned. The start-up file is redirected into the test's folder
(``startup_file``). A restart that is supported would end the server process, so the stop signal is recorded instead of sent (``server_stop``).
"""
import base64
import os
import signal

import pytest

from testkit import seed

OLD_KEY = base64.b64encode(b"o" * 32).decode()
NEW_KEY = base64.b64encode(b"n" * 32).decode()


def saved_values(path):
    """The start-up file as ``{name: value}``."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            values[name] = value
    return values


def key_row(response, key):
    return next(row for row in response.json()["keys"] if row["key"] == key)


def test_replacing_an_unknown_key_is_refused(client, startup_file):
    response = client.post("/api/v1/system/startup-settings/keys/no_such_key", json={})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "no_such_key", "reason": "unknown_key"}
    assert not startup_file.exists()


@pytest.mark.parametrize("key, value, reason", [
    ("totp_encrypt_key", "not-a-key", "key_not_base64_32"),
    ("ai_encrypt_key", "bad", "key_not_base64_32"),
    ("git_encrypt_key", "bad", "key_not_base64_32"),
    ("ai_evaluation_hmac_key", "short", "key_not_base64_32"),
    ("agent_pepper", "short", "key_too_short"),
    ("token_pepper", "short", "key_too_short"),
    ("agent_pepper", "line\nbreak", "key_invalid"),
])
def test_an_invalid_key_is_refused_with_the_reason_and_nothing_is_written(client, startup_file, key, value, reason):
    response = client.post(f"/api/v1/system/startup-settings/keys/{key}", json={"value": value})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": key, "reason": reason}
    assert not startup_file.exists()


def test_a_generated_key_is_saved_with_the_old_one_kept_and_never_returned(client, startup_file, set_env):
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY", OLD_KEY)
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", None)

    response = client.post("/api/v1/system/startup-settings/keys/totp_encrypt_key", json={})

    assert response.status_code == 200
    saved = saved_values(startup_file)
    assert saved["FLOWGATE_TOTP_ENCRYPT_KEY_PREV"] == OLD_KEY and saved["FLOWGATE_TOTP_ENCRYPT_KEY"] != OLD_KEY
    assert len(base64.b64decode(saved["FLOWGATE_TOTP_ENCRYPT_KEY"])) == 32
    assert key_row(response, "totp_encrypt_key") == {"key": "totp_encrypt_key", "set": True, "pending": True}
    assert OLD_KEY not in response.text and saved["FLOWGATE_TOTP_ENCRYPT_KEY"] not in response.text
    assert response.json()["pending_count"] == 1


def test_a_typed_key_is_saved_as_typed(client, startup_file, set_env):
    set_env("FLOWGATE_GIT_ENCRYPT_KEY", OLD_KEY)
    set_env("FLOWGATE_GIT_ENCRYPT_KEY_PREV", None)

    response = client.post("/api/v1/system/startup-settings/keys/git_encrypt_key", json={"value": NEW_KEY})

    assert response.status_code == 200
    assert saved_values(startup_file)["FLOWGATE_GIT_ENCRYPT_KEY"] == NEW_KEY and NEW_KEY not in response.text


def test_the_key_that_is_already_in_force_is_refused_as_unchanged(client, startup_file, set_env):
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY", OLD_KEY)
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", None)

    response = client.post("/api/v1/system/startup-settings/keys/totp_encrypt_key", json={"value": OLD_KEY})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "totp_encrypt_key", "reason": "key_unchanged"}
    assert not startup_file.exists()


def test_a_second_replacement_is_refused_while_the_earlier_key_may_still_be_in_use(client, startup_file, set_env):
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY", NEW_KEY)
    set_env("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", OLD_KEY)

    response = client.post("/api/v1/system/startup-settings/keys/totp_encrypt_key", json={})

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "totp_encrypt_key", "reason": "previous_key_in_use"}
    assert not startup_file.exists()


def test_a_pepper_is_generated_or_typed_and_never_returned(client, startup_file):
    generated = client.post("/api/v1/system/startup-settings/keys/agent_pepper", json={})

    assert generated.status_code == 200
    first = saved_values(startup_file)["FLOWGATE_AGENT_PEPPER"]
    assert len(first) == 64 and first not in generated.text
    typed = client.post("/api/v1/system/startup-settings/keys/agent_pepper", json={"value": "typed-pepper-typed-pepper"})
    assert typed.status_code == 200
    assert saved_values(startup_file)["FLOWGATE_AGENT_PEPPER"] == "typed-pepper-typed-pepper"
    assert key_row(typed, "agent_pepper")["pending"] is True


def test_a_token_pepper_replacement_adds_an_id_and_keeps_the_old_ones(client, startup_file):
    first = client.post("/api/v1/system/startup-settings/keys/token_pepper", json={})

    assert first.status_code == 200
    saved = saved_values(startup_file)
    active = saved["FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"]
    assert active != "test" and len(saved[f"FLOWGATE_TOKEN_PEPPER_{active}"]) == 64
    assert "FLOWGATE_TOKEN_PEPPER_test" not in saved
    again = client.post("/api/v1/system/startup-settings/keys/token_pepper", json={"value": "typed-pepper-typed-pepper"})
    assert again.status_code == 200
    saved = saved_values(startup_file)
    assert saved["FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"] != active and f"FLOWGATE_TOKEN_PEPPER_{active}" not in saved
    assert saved[f"FLOWGATE_TOKEN_PEPPER_{saved['FLOWGATE_TOKEN_PEPPER_ACTIVE_ID']}"] == "typed-pepper-typed-pepper"


def test_the_signing_key_may_be_set_while_none_is_in_force(client, signing_key_unset, startup_file):
    response = client.post("/api/v1/system/startup-settings/keys/ai_evaluation_hmac_key", json={})

    assert response.status_code == 200
    assert len(base64.b64decode(saved_values(startup_file)["FLOWGATE_AI_EVALUATION_HMAC_KEY"])) == 32
    assert key_row(response, "ai_evaluation_hmac_key") == {"key": "ai_evaluation_hmac_key", "set": True, "pending": True}


def test_the_signing_key_is_not_changed_once_evaluations_were_signed_with_it(client, signing_key_in_use, startup_file):
    response = client.post("/api/v1/system/startup-settings/keys/ai_evaluation_hmac_key", json={})

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "ai_evaluation_hmac_key", "reason": "key_in_use"}
    assert not startup_file.exists()


def test_a_start_up_file_that_cannot_be_written_fails_the_key_replacement(client, unwritable_startup_file):
    response = client.post("/api/v1/system/startup-settings/keys/agent_pepper", json={})

    assert response.status_code == 500
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "agent_pepper", "reason": "file_not_writable"}


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_replace_a_key_or_restart(api_client, startup_file, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))

    assert outsider.post("/api/v1/system/startup-settings/keys/agent_pepper", json={}).status_code == 403
    assert outsider.post("/api/v1/system/restart").status_code == 403
    assert not startup_file.exists()


def test_replacing_a_key_or_restarting_requires_signing_in(anon_client, api_client, startup_file):
    garbage = api_client(token="not-a-token")

    assert anon_client.post("/api/v1/system/startup-settings/keys/agent_pepper", json={}).status_code == 401
    assert anon_client.post("/api/v1/system/restart").status_code == 401
    assert garbage.post("/api/v1/system/restart").status_code == 401
    assert not startup_file.exists()


def test_a_restart_is_refused_where_nothing_starts_the_server_again(client, startup_file, server_stop):
    response = client.post("/api/v1/system/restart")

    assert response.status_code == 409
    assert server_stop.signals == []
    assert response.json()["detail"] == {"code": "startup_setting_invalid", "key": "restart", "reason": "restart_not_supported"}


def test_a_restart_under_a_service_manager_answers_and_stops_the_server_process(client, startup_file, set_env, server_stop):
    set_env("FLOWGATE_SERVICE_MANAGED", "1")

    response = client.post("/api/v1/system/restart")

    assert response.status_code == 200
    assert response.json() == {"restarting": True}
    assert server_stop.signals == [(os.getpid(), signal.SIGTERM)]


def test_a_restart_in_a_container_is_supported_as_well(client, container_host, server_stop):
    response = client.post("/api/v1/system/restart")

    assert response.status_code == 200 and response.json() == {"restarting": True}
    assert server_stop.signals == [(os.getpid(), signal.SIGTERM)]


def test_a_refused_caller_stops_nothing_even_where_a_restart_is_supported(api_client, startup_file, set_env, server_stop):
    set_env("FLOWGATE_SERVICE_MANAGED", "1")
    outsider = api_client(seed.users.create_user())

    response = outsider.post("/api/v1/system/restart")

    assert response.status_code == 403
    assert server_stop.signals == []
