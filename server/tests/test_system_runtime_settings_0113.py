"""F113: operating values moved from FLOWGATE_* environment variables to the System screens.

- runtime_values / runtime_service: a saved value wins over the environment and applies
  without a restart; the environment keeps applying until something is saved.
- startup_env / startup_service: values for the next start go to one file; keys are replaced
  without ever being returned.
- fixed_tuning: internal timings no longer follow a deployment's environment.
"""
from __future__ import annotations

import base64
import os

import pytest

import startup_env
from flowgate.account.settings.system import runtime_service, runtime_values, startup_service
from flowgate.shared import fixed_tuning


class _Rows:
    """system_settings stand-in: the three repository calls the modules use."""

    def __init__(self):
        self.rows: dict[str, str] = {}

    def list_settings(self):
        return [{"setting_key": k, "setting_value": v} for k, v in self.rows.items()]

    def set_value(self, key, value, value_type="string", description=None, updated_by=None):
        self.rows[key] = value
        return {"setting_key": key, "setting_value": value}

    def delete(self, key):
        self.rows.pop(key, None)


@pytest.fixture()
def rows(monkeypatch):
    stand_in = _Rows()
    for name in ("list_settings", "set_value", "delete"):
        monkeypatch.setattr(runtime_values._db, name, getattr(stand_in, name))
    monkeypatch.setattr(runtime_service._connection, "get_store", lambda: object())   # no transaction to open
    runtime_values.use_store_in_tests(True)
    yield stand_in
    runtime_values.use_store_in_tests(False)


@pytest.fixture(autouse=True)
def _environment_as_found():
    """Importing config mirrors .env keys into os.environ; leave the environment as it was."""
    before = dict(os.environ)
    yield
    for key in set(os.environ) - set(before):
        del os.environ[key]
    os.environ.update(before)


@pytest.fixture()
def startup_file(monkeypatch, tmp_path):
    monkeypatch.setattr(startup_env, "_path", tmp_path / ".env.startup")
    return tmp_path / ".env.startup"


# ── values that apply at once ────────────────────────────────────────────────

def test_environment_applies_until_a_value_is_saved(rows, monkeypatch):
    from flowgate.delivery.gate.jobs import runner, store

    monkeypatch.setenv("FLOWGATE_RETRY_MAX_ATTEMPTS", "11")
    assert store.retry_max_attempts() == 11
    runtime_service.save({"retry_max_attempts": 3})
    assert store.retry_max_attempts() == 3                  # saved wins, no restart
    runtime_service.save({"retry_max_attempts": None})
    assert store.retry_max_attempts() == 11                 # removed: the environment again
    monkeypatch.delenv("FLOWGATE_JOB_WORKERS_PER_INSTANCE", raising=False)
    assert runner.job_workers_per_instance() == 2
    runtime_service.save({"job_workers_per_instance": 5})
    assert runner.job_workers_per_instance() == 5


def test_self_check_cap_follows_the_saved_value_inside_the_processor_count(rows, monkeypatch):
    from flowgate.delivery.report.self_check import policy, queue

    monkeypatch.setattr(policy, "processor_ids", lambda: list(range(8)))
    monkeypatch.setenv("FLOWGATE_SELFCHECK_HOST_LIMIT", "2")
    assert policy.host_capacity() == (2, 1)
    runtime_service.save({"selfcheck_host_limit": 6, "selfcheck_serial_reserve": 2})
    assert policy.host_capacity() == (6, 2)
    # F127-3: the pool is the Self-check line's concurrency x CPU (2): 6 = three runs of two processors.
    assert queue.worker_count() == 3 and queue.worker_pool_size() == 8
    assert rows.rows["command_selfcheck_concurrency"] == "3" and "selfcheck_host_limit" not in rows.rows
    with pytest.raises(runtime_values.InvalidValue) as refused:
        runtime_service.save({"selfcheck_host_limit": 12})  # more than this server's processors
    assert (refused.value.code, refused.value.params) == ("above_max", {"max": 8})
    assert policy.host_capacity({"FLOWGATE_SELFCHECK_HOST_LIMIT": "3"}) == (3, 1)   # an explicit mapping is the caller's


def test_a_refused_value_saves_nothing(rows):
    with pytest.raises(runtime_values.InvalidValue):
        runtime_service.save({"retry_max_attempts": 4, "agent_api_base": "flowgate.example.com/api"})
    assert rows.rows == {}
    with pytest.raises(runtime_values.InvalidValue) as refused:
        runtime_service.save({"no_such_key": 1})
    assert refused.value.code == "unknown_key"


def test_addresses_logs_and_limits_read_the_saved_value(rows, monkeypatch):
    from flowgate.ai.source import source_fingerprint
    from flowgate.app.http import request_scope_middleware
    from flowgate.flow.graph.engine.nodes import operator_base
    from flowgate.workspace.document.inbox import routes as inbox_routes

    runtime_service.save({
        "operator_api_base": "https://flowgate.example.com/", "query_log": True,
        "inbox_dryrun_max": 9, "inbox_content_max_bytes": 20 * runtime_values.MIB, "source_max_files": 7,
    })
    assert rows.rows["operator_api_base"] == "https://flowgate.example.com"
    assert operator_base.configured_base().startswith("https://flowgate.example.com")
    assert request_scope_middleware._query_log_enabled() is True
    assert inbox_routes._dryrun_max() == 9 and inbox_routes._content_max() == 20 * runtime_values.MIB
    assert source_fingerprint.max_files() == 7
    described = {item["key"]: item for item in runtime_service.describe()["items"]}
    assert described["inbox_dryrun_max"]["value"] == 9 and described["inbox_dryrun_max"]["default"] == 5
    assert described["query_log"]["value"] is True


def test_the_store_is_not_read_in_a_test_run_unless_asked(monkeypatch):
    calls = []
    monkeypatch.setattr(runtime_values._db, "list_settings", lambda: calls.append(1) or [])
    assert runtime_values.stored_int("retry_max_attempts") is None
    assert calls == []


# ── internal timings ─────────────────────────────────────────────────────────

def test_internal_timings_ignore_the_environment_outside_a_test_run(monkeypatch):
    from flowgate.infra.git.locks import manager

    monkeypatch.setenv("FLOWGATE_LOCK_HEARTBEAT_INTERVAL_SEC", "40")
    assert manager.heartbeat_interval_sec() == 40           # a test run may still override
    monkeypatch.setenv("TESTING", "0")
    assert fixed_tuning.override("FLOWGATE_LOCK_HEARTBEAT_INTERVAL_SEC") is None
    assert manager.heartbeat_interval_sec() == 15


# ── values for the next start ────────────────────────────────────────────────

def test_startup_file_round_trip_and_apply(startup_file, monkeypatch):
    startup_env.update({"FLOWGATE_NODE_ID": "node-a", "FLOWGATE_PORT": "8090"})
    startup_env.update({"FLOWGATE_PORT": None, "DB_LOG": "true"})
    assert startup_env.read() == {"FLOWGATE_NODE_ID": "node-a", "DB_LOG": "true"}
    with pytest.raises(ValueError):
        startup_env.write({"A": "x\ny"})
    monkeypatch.setattr(startup_env, "_applied", False)
    monkeypatch.setenv("TESTING", "0")
    monkeypatch.setenv("FLOWGATE_NODE_ID", "from-service")
    startup_env.apply()
    assert os.environ["FLOWGATE_NODE_ID"] == "node-a"        # the saved value wins at start


def test_startup_save_validates_and_reports_what_waits_for_a_restart(startup_file, monkeypatch, tmp_path):
    monkeypatch.setattr(startup_env, "in_container", lambda: False)
    monkeypatch.setenv("FLOWGATE_NODE_ID", "node-a")
    for bad, code in (({"port": "70000"}, "port_out_of_range"), ({"node_id": "a b"}, "node_id_invalid"),
                      ({"voice_dir": "relative/dir"}, "dir_not_absolute"),
                      ({"cli_env_passthrough": "PATH, 1BAD"}, "env_name_invalid"),
                      ({"dependency_pin_policy": "maybe"}, "policy_invalid")):
        with pytest.raises(startup_service.StartupError) as refused:
            startup_service.save(bad)
        assert refused.value.code == code
    assert startup_env.read() == {}
    voice = tmp_path / "voice"
    startup_service.save({"node_id": "node-b", "voice_dir": str(voice), "cli_env_passthrough": "PATH, LANG"})
    assert voice.is_dir()
    assert startup_env.read()["FLOWGATE_CLI_ENV_PASSTHROUGH"] == "PATH,LANG"
    view = startup_service.describe()
    items = {item["key"]: item for item in view["items"]}
    assert items["node_id"] == {"key": "node_id", "kind": "node", "applied": "node-a", "value": "node-b",
                                "pending": True, "default": ""}
    assert items["port"]["pending"] is False
    # the reset button's target: every line has one except the data folder
    assert {key: item["default"] for key, item in items.items()} == {
        "port": "8089", "bind_host": "0.0.0.0", "node_id": "", "storage_dir": None, "voice_dir": "",
        "design_reopen_dir": "", "cli_env_passthrough": "", "dependency_pin_policy": "warn", "db_log": "false",
    }
    for key, default in startup_service.DEFAULTS.items():    # a reset saves the default: it must be accepted
        if key != "port":                                    # (the port also needs the port to be free)
            assert startup_service._canonical(key, default, {}) == default
    startup_service.save({"node_id": "node-a"})              # back to what runs now: nothing waits
    assert {i["key"]: i["pending"] for i in startup_service.describe()["items"]}["node_id"] is False


def test_container_keeps_port_and_storage_out_of_the_screen(startup_file, monkeypatch):
    monkeypatch.setattr(startup_env, "in_container", lambda: True)
    keys = {item["key"] for item in startup_service.describe()["items"]}
    assert not ({"port", "bind_host", "storage_dir"} & keys) and "node_id" in keys
    with pytest.raises(startup_service.StartupError):
        startup_service.save({"port": "8090"})


def test_key_replacement_keeps_the_old_key_readable_and_never_returns_it(startup_file, monkeypatch):
    old = base64.b64encode(b"o" * 32).decode()
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY", old)
    monkeypatch.delenv("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", raising=False)
    with pytest.raises(startup_service.StartupError) as refused:
        startup_service.replace_secret("totp_encrypt_key", "not-a-key")
    assert refused.value.code == "key_not_base64_32"
    startup_service.replace_secret("totp_encrypt_key", None)
    saved = startup_env.read()
    assert saved["FLOWGATE_TOTP_ENCRYPT_KEY_PREV"] == old and saved["FLOWGATE_TOTP_ENCRYPT_KEY"] != old
    assert len(base64.b64decode(saved["FLOWGATE_TOTP_ENCRYPT_KEY"])) == 32
    view = startup_service.describe()
    assert {"key": "totp_encrypt_key", "set": True, "pending": True} in view["keys"]
    assert old not in repr(view) and saved["FLOWGATE_TOTP_ENCRYPT_KEY"] not in repr(view)
    # after the restart the earlier key is still kept: a second replacement is refused
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY", saved["FLOWGATE_TOTP_ENCRYPT_KEY"])
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", old)
    with pytest.raises(startup_service.StartupError) as refused:
        startup_service.replace_secret("totp_encrypt_key", None)
    assert (refused.value.code, refused.value.status) == ("previous_key_in_use", 409)


def test_token_pepper_replacement_adds_an_id_and_keeps_the_old_ones(startup_file, monkeypatch):
    monkeypatch.setenv("FLOWGATE_TOKEN_PEPPER_ACTIVE_ID", "V1")
    monkeypatch.setenv("FLOWGATE_TOKEN_PEPPER_V1", "pepper-one-pepper-one")
    startup_service.replace_secret("token_pepper", None)
    saved = startup_env.read()
    assert saved["FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"] == "R1" and len(saved["FLOWGATE_TOKEN_PEPPER_R1"]) == 64
    assert "FLOWGATE_TOKEN_PEPPER_V1" not in saved            # untouched: its tokens still verify
    startup_service.replace_secret("token_pepper", "typed-pepper-typed-pepper")    # again before the restart
    saved = startup_env.read()
    assert saved["FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"] == "R2" and "FLOWGATE_TOKEN_PEPPER_R1" not in saved
    assert saved["FLOWGATE_TOKEN_PEPPER_R2"] == "typed-pepper-typed-pepper"


def test_signing_key_is_set_once_and_not_changed_after_use(startup_file, monkeypatch):
    monkeypatch.setattr(startup_service, "_key_file", lambda key: None)
    monkeypatch.delenv("FLOWGATE_AI_EVALUATION_HMAC_KEY", raising=False)
    monkeypatch.setattr(startup_service, "_current_secret", lambda key: "")
    monkeypatch.setattr(startup_service, "_signing_key_used", lambda: True)
    with pytest.raises(startup_service.StartupError) as refused:
        startup_service.replace_secret("ai_evaluation_hmac_key", "short")
    assert refused.value.code == "key_not_base64_32"
    startup_service.replace_secret("ai_evaluation_hmac_key", None)        # none yet: it may be set
    assert len(base64.b64decode(startup_env.read()["FLOWGATE_AI_EVALUATION_HMAC_KEY"])) == 32
    monkeypatch.setattr(startup_service, "_current_secret", lambda key: "in-force")
    with pytest.raises(startup_service.StartupError) as refused:
        startup_service.replace_secret("ai_evaluation_hmac_key", None)
    assert (refused.value.code, refused.value.status) == ("key_in_use", 409)


def test_restart_is_refused_where_nothing_starts_the_server_again(monkeypatch):
    monkeypatch.setattr(startup_env, "in_container", lambda: False)
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    monkeypatch.delenv(startup_service.SERVICE_MANAGED_ENV, raising=False)
    assert startup_service.restart_supported() is False
    with pytest.raises(startup_service.StartupError) as refused:
        startup_service.restart()
    assert refused.value.code == "restart_not_supported"
