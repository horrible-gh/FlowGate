"""System > AI run / Connection and logs values: what a save stores, what the server applies afterwards."""
import pytest

from testkit import seed


def items(response):
    return {item["key"]: item for item in response.json()["items"]}


def rows_of(response):
    return {row["setting_key"]: row for row in response.json()["settings"]}


def stored_state(client):
    """Everything a save can change: the applied values and the stored rows."""
    return client.get("/api/v1/system/runtime-settings").json(), client.get("/api/v1/system/settings").json()


def test_every_runtime_value_is_listed_with_its_default_and_range(client, saved_values_apply):
    response = client.get("/api/v1/system/runtime-settings")

    assert response.status_code == 200
    rows = items(response)
    assert {"policy_reject_limit", "retry_max_attempts", "query_log", "agent_api_base"} <= set(rows)
    reject = rows["policy_reject_limit"]
    assert (reject["kind"], reject["default"], reject["min"], reject["max"]) == ("int", 2, 1, 10)
    assert rows["query_log"]["kind"] == "bool" and rows["agent_api_base"]["kind"] == "origin"


def test_saved_values_are_applied_and_stored_as_setting_rows(client, saved_values_apply):
    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 4, "query_log": True}})

    assert response.status_code == 200
    assert (items(response)["policy_reject_limit"]["value"], items(response)["query_log"]["value"]) == (4, True)
    listed = items(client.get("/api/v1/system/runtime-settings"))
    assert listed["policy_reject_limit"]["value"] == 4 and listed["query_log"]["value"] is True
    rows = rows_of(client.get("/api/v1/system/settings"))
    assert (rows["policy_reject_limit"]["setting_value"], rows["policy_reject_limit"]["value_type"]) == ("4", "integer")
    assert (rows["query_log"]["setting_value"], rows["query_log"]["value_type"]) == ("true", "boolean")


def test_a_later_save_replaces_the_saved_value(client, saved_values_apply):
    client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 4}})

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 6}})

    assert response.status_code == 200
    assert items(client.get("/api/v1/system/runtime-settings"))["policy_reject_limit"]["value"] == 6
    assert rows_of(client.get("/api/v1/system/settings"))["policy_reject_limit"]["setting_value"] == "6"


def test_a_null_removes_the_saved_value_and_the_default_applies_again(client, saved_values_apply, set_env):
    set_env("FLOWGATE_POLICY_REJECT_LIMIT", None)
    client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 4}})
    assert "policy_reject_limit" in rows_of(client.get("/api/v1/system/settings"))

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": None}})

    assert response.status_code == 200
    assert items(response)["policy_reject_limit"]["value"] == 2
    assert items(client.get("/api/v1/system/runtime-settings"))["policy_reject_limit"]["value"] == 2
    assert "policy_reject_limit" not in rows_of(client.get("/api/v1/system/settings"))


def test_a_saved_value_wins_over_the_environment_until_a_null_removes_it(client, saved_values_apply, set_env):
    set_env("FLOWGATE_RETRY_MAX_ATTEMPTS", 11)
    set_env("FLOWGATE_JOB_WORKERS_PER_INSTANCE", None)
    assert items(client.get("/api/v1/system/runtime-settings"))["retry_max_attempts"]["value"] == 11

    client.patch("/api/v1/system/runtime-settings", json={"updates": {"retry_max_attempts": 3, "job_workers_per_instance": 5}})
    saved = items(client.get("/api/v1/system/runtime-settings"))
    assert (saved["retry_max_attempts"]["value"], saved["job_workers_per_instance"]["value"]) == (3, 5)

    client.patch("/api/v1/system/runtime-settings", json={"updates": {"retry_max_attempts": None, "job_workers_per_instance": None}})
    removed = items(client.get("/api/v1/system/runtime-settings"))
    assert (removed["retry_max_attempts"]["value"], removed["job_workers_per_instance"]["value"]) == (11, 2)
    rows = rows_of(client.get("/api/v1/system/settings"))
    assert "retry_max_attempts" not in rows and "job_workers_per_instance" not in rows


def test_addresses_logs_and_limits_report_the_saved_values(client, saved_values_apply):
    mib = 1024 * 1024

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {
        "agent_api_base": "https://flowgate.example.com/", "query_log": True, "inbox_dryrun_max": 9,
        "inbox_content_max_bytes": 20 * mib, "source_max_files": 7}})

    assert response.status_code == 200
    listed = items(client.get("/api/v1/system/runtime-settings"))
    assert listed["agent_api_base"]["value"] == "https://flowgate.example.com"
    assert (listed["inbox_dryrun_max"]["value"], listed["inbox_dryrun_max"]["default"]) == (9, 5)
    assert listed["inbox_content_max_bytes"]["value"] == 20 * mib and listed["source_max_files"]["value"] == 7
    assert rows_of(client.get("/api/v1/system/settings"))["agent_api_base"]["setting_value"] == "https://flowgate.example.com"


def test_an_origin_is_saved_without_its_trailing_slash(client, saved_values_apply):
    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"agent_api_base": "https://agents.example.test/"}})

    assert response.status_code == 200
    assert items(client.get("/api/v1/system/runtime-settings"))["agent_api_base"]["value"] == "https://agents.example.test"
    assert rows_of(client.get("/api/v1/system/settings"))["agent_api_base"]["setting_value"] == "https://agents.example.test"


def test_the_old_selfcheck_pool_value_is_stored_as_the_selfcheck_concurrency(client, saved_values_apply):
    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_host_limit": 1}})

    assert response.status_code == 200
    rows = rows_of(client.get("/api/v1/system/settings"))
    assert rows["command_selfcheck_concurrency"]["setting_value"] == "1" and "selfcheck_host_limit" not in rows
    selfcheck = client.get("/api/v1/system/command-limits").json()["lines"][0]
    assert selfcheck["line"] == "selfcheck" and selfcheck["concurrency"]["value"] == 1

    processors = client.get("/api/v1/system/command-limits").json()["processors"]
    refused = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_host_limit": processors + 1}})
    assert refused.status_code == 422
    assert (refused.json()["detail"]["reason"], refused.json()["detail"]["params"]) == ("above_max", {"max": processors})


@pytest.mark.parametrize("key, value, reason", [
    ("policy_reject_limit", 0, "below_min"),
    ("policy_reject_limit", 11, "above_max"),
    ("policy_reject_limit", "many", "not_integer"),
    ("query_log", "maybe", "not_boolean"),
    ("agent_api_base", "ftp://host", "not_origin"),
    ("agent_api_base", "http://host/path", "not_origin"),
    ("nonsense_key", 1, "unknown_key"),
])
def test_an_invalid_value_is_refused_with_the_key_and_the_reason(client, key, value, reason):
    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {key: value}})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "runtime_setting_invalid" and detail["key"] == key and detail["reason"] == reason


def test_the_range_is_reported_in_the_refusal(client):
    detail = client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 11}}).json()["detail"]

    assert detail["params"] == {"max": 10}


@pytest.mark.parametrize("updates, key, reason", [
    ({"policy_reject_limit": 3, "retry_max_attempts": 0}, "retry_max_attempts", "below_min"),
    ({"retry_max_attempts": 4, "agent_api_base": "flowgate.example.com/api"}, "agent_api_base", "not_origin"),
    ({"policy_reject_limit": 3, "nonsense_key": 1}, "nonsense_key", "unknown_key"),
])
def test_nothing_is_saved_when_one_value_among_several_is_wrong(client, saved_values_apply, updates, key, reason):
    client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 5}})
    before = stored_state(client)

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": updates})

    assert response.status_code == 422
    assert (response.json()["detail"]["key"], response.json()["detail"]["reason"]) == (key, reason)
    assert stored_state(client) == before
    assert items(client.get("/api/v1/system/runtime-settings"))["policy_reject_limit"]["value"] == 5


def test_a_body_without_updates_is_refused(client):
    assert client.patch("/api/v1/system/runtime-settings", json={}).status_code == 422
    assert client.patch("/api/v1/system/runtime-settings", json={"updates": ["policy_reject_limit"]}).status_code == 422


def test_the_deny_list_unblocks_names_in_lower_case_and_sorted(client, saved_values_apply):
    first = items(client.get("/api/v1/system/runtime-settings"))["selfcheck_unblocked"]
    assert (first["kind"], first["value"], first["default"]) == ("names", "", "")
    assert [group["id"] for group in first["groups"] if group["locked"]] == ["shell", "privilege", "launch"]
    assert "npx" in first["fetch_and_run"]

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": ["Make", " npx "]}})

    assert response.status_code == 200
    assert items(client.get("/api/v1/system/runtime-settings"))["selfcheck_unblocked"]["value"] == "make,npx"
    assert rows_of(client.get("/api/v1/system/settings"))["selfcheck_unblocked"]["setting_value"] == "make,npx"
    client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": "npx"}})
    assert items(client.get("/api/v1/system/runtime-settings"))["selfcheck_unblocked"]["value"] == "npx"
    client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": None}})
    assert items(client.get("/api/v1/system/runtime-settings"))["selfcheck_unblocked"]["value"] == ""


@pytest.mark.parametrize("name", ["bash", "sudo", "xargs", "env", "powershell"])
def test_a_locked_name_is_never_unblocked_and_nothing_of_that_save_is_stored(client, saved_values_apply, name):
    before = stored_state(client)

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": ["make", name]}})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "runtime_setting_invalid", "key": "selfcheck_unblocked",
                                         "reason": "name_locked", "params": {"name": name}}
    assert stored_state(client) == before


def test_a_deny_list_name_that_is_not_blocked_is_refused_and_nothing_is_stored(client, saved_values_apply):
    before = stored_state(client)

    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": ["no-such-command"]}})

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "name_not_blocked"
    assert response.json()["detail"]["params"] == {"name": "no-such-command"}
    assert stored_state(client) == before


def test_the_names_only_execute_mode_refuses_come_apart_from_the_deny_list_and_cannot_be_saved(client, saved_values_apply):
    row = items(client.get("/api/v1/system/runtime-settings"))["selfcheck_unblocked"]
    before = stored_state(client)

    blocked = {name for group in row["groups"] for name in group["names"]}
    only_execute = {name for group in row["execute_groups"] for name in group["names"]}
    assert [group["id"] for group in row["execute_groups"]] == ["execute_files", "execute_run"]
    assert {"tee", "timeout"} <= only_execute and not only_execute & blocked
    assert set(row["execute_marks"]) <= blocked and row["execute_marks"]["git"] == "read_only"

    for name in ("tee", "timeout"):
        response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": [name]}})
        assert (response.status_code, response.json()["detail"]["reason"]) == (422, "name_not_blocked")
    assert stored_state(client) == before


@pytest.mark.parametrize("value", [5, True])
def test_a_deny_list_value_that_is_not_a_list_of_names_is_refused(client, value):
    response = client.patch("/api/v1/system/runtime-settings", json={"updates": {"selfcheck_unblocked": value}})

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "not_names"


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_read_or_change_runtime_values(client, api_client, saved_values_apply, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))
    before = stored_state(client)

    assert outsider.get("/api/v1/system/runtime-settings").status_code == 403
    assert outsider.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 3}}).status_code == 403
    assert stored_state(client) == before


def test_runtime_values_require_signing_in(anon_client, api_client):
    assert anon_client.get("/api/v1/system/runtime-settings").status_code == 401
    assert anon_client.patch("/api/v1/system/runtime-settings", json={"updates": {"policy_reject_limit": 3}}).status_code == 401
    assert api_client(token="not-a-token").get("/api/v1/system/runtime-settings").status_code == 401
