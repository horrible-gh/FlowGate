"""System > Command execution: per line CPU / RAM / concurrency, the RAM budget, the wait limit and the live status."""
from datetime import date, timedelta

import pytest

from testkit import seed

GIB = 1024 ** 3
LINES = ["selfcheck", "ai", "card", "test"]


def by_line(body):
    return {entry["line"]: entry for entry in body["lines"]}


def rows_of(response):
    return {row["setting_key"]: row for row in response.json()["settings"]}


def stored_state(client):
    """Everything a save can change: the screen and the stored rows."""
    return client.get("/api/v1/system/command-limits").json(), client.get("/api/v1/system/settings").json()


def test_the_command_limits_list_every_line_with_its_defaults(client, saved_values_apply):
    response = client.get("/api/v1/system/command-limits")

    body = response.json()
    assert response.status_code == 200
    assert {"lines", "budget", "wait_sec", "selfcheck", "processors", "ram_limit"} <= set(body)
    assert [entry["line"] for entry in body["lines"]] == LINES
    for entry in body["lines"]:
        assert entry["ram_mb"]["value"] == entry["ram_mb"]["default"]
        assert entry["concurrency"]["value"] == entry["concurrency"]["default"]
        assert entry["cpu"]["value"] == min(entry["cpu"]["default"], body["processors"])
        assert entry["cpu"]["max"] == body["processors"]
    assert (by_line(body)["card"]["ram_mb"]["default"], by_line(body)["test"]["concurrency"]["default"]) == (2048, 1)
    assert body["wait_sec"]["key"] == "command_wait_sec" and body["wait_sec"]["value"] == body["wait_sec"]["default"]


def test_saved_values_apply_to_the_next_command_and_are_stored(client, saved_values_apply):
    processors = client.get("/api/v1/system/command-limits").json()["processors"]

    response = client.patch("/api/v1/system/command-limits", json={"updates": {
        "command_ai_ram_mb": 1024, "command_card_concurrency": 0, "command_wait_sec": 600, "command_ai_cpu": processors}})

    assert response.status_code == 200
    screen = by_line(response.json())
    assert (screen["ai"]["ram_mb"]["value"], screen["card"]["concurrency"]["value"]) == (1024, 0)
    assert response.json()["wait_sec"]["value"] == 600 and screen["ai"]["cpu"]["value"] == processors
    status = by_line(client.get("/api/v1/system/command-limits/status").json())
    assert (status["ai"]["ram_mb"], status["card"]["concurrency"]) == (1024, 0)
    rows = rows_of(client.get("/api/v1/system/settings"))
    assert [rows[key]["setting_value"] for key in ("command_ai_ram_mb", "command_card_concurrency", "command_wait_sec")] == [
        "1024", "0", "600"]


def test_a_null_removes_the_saved_value_and_the_default_applies_again(client, saved_values_apply):
    client.patch("/api/v1/system/command-limits", json={"updates": {"command_ai_ram_mb": 1024}})
    assert "command_ai_ram_mb" in rows_of(client.get("/api/v1/system/settings"))

    response = client.patch("/api/v1/system/command-limits", json={"updates": {"command_ai_ram_mb": None}})

    assert response.status_code == 200 and by_line(response.json())["ai"]["ram_mb"]["value"] == 3072
    assert by_line(client.get("/api/v1/system/command-limits").json())["ai"]["ram_mb"]["value"] == 3072
    assert by_line(client.get("/api/v1/system/command-limits/status").json())["ai"]["ram_mb"] == 3072
    assert "command_ai_ram_mb" not in rows_of(client.get("/api/v1/system/settings"))


def test_a_cpu_count_above_the_processors_of_the_server_is_refused(client):
    processors = client.get("/api/v1/system/command-limits").json()["processors"]

    response = client.patch("/api/v1/system/command-limits", json={"updates": {"command_card_cpu": processors + 1}})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert (detail["key"], detail["reason"], detail["params"]) == ("command_card_cpu", "above_max", {"max": processors})


@pytest.mark.parametrize("updates, key, reason", [
    ({"command_ai_ram_mb": 1024, "command_wait_sec": 0}, "command_wait_sec", "below_min"),
    ({"command_card_concurrency": 1, "command_ai_ram_mb": 63}, "command_ai_ram_mb", "below_min"),
    ({"command_wait_sec": 600, "policy_reject_limit": 3}, "policy_reject_limit", "unknown_key"),
])
def test_nothing_is_saved_when_one_value_among_several_is_wrong(client, saved_values_apply, updates, key, reason):
    client.patch("/api/v1/system/command-limits", json={"updates": {"command_card_ram_mb": 512}})
    before = stored_state(client)

    response = client.patch("/api/v1/system/command-limits", json={"updates": updates})

    assert response.status_code == 422
    assert (response.json()["detail"]["key"], response.json()["detail"]["reason"]) == (key, reason)
    assert stored_state(client) == before
    assert by_line(client.get("/api/v1/system/command-limits").json())["card"]["ram_mb"]["value"] == 512


def test_a_value_outside_the_command_screen_is_refused(client):
    response = client.patch("/api/v1/system/command-limits", json={"updates": {"policy_reject_limit": 3}})

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "unknown_key"


@pytest.mark.parametrize("value, reason", [(0, "below_min"), (86401, "above_max"), ("soon", "not_integer")])
def test_a_command_wait_outside_its_range_is_refused(client, value, reason):
    response = client.patch("/api/v1/system/command-limits", json={"updates": {"command_wait_sec": value}})

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == reason


def test_a_body_without_updates_is_refused(client):
    assert client.patch("/api/v1/system/command-limits", json={}).status_code == 422


def test_the_ram_budget_is_saved_and_zero_gives_back_the_automatic_budget(client, saved_values_apply):
    client.patch("/api/v1/system/command-limits", json={"updates": {"command_ram_budget_mb": 8000}})

    saved = client.get("/api/v1/system/command-limits").json()["budget"]
    assert (saved["value"], saved["effective_mb"], saved["source"]) == (8000, 8000, "saved")
    assert rows_of(client.get("/api/v1/system/settings"))["command_ram_budget_mb"]["setting_value"] == "8000"
    client.patch("/api/v1/system/command-limits", json={"updates": {"command_ram_budget_mb": 0}})
    automatic = client.get("/api/v1/system/command-limits").json()["budget"]
    assert (automatic["value"], automatic["source"]) == (0, "auto")


def test_the_automatic_budget_of_a_28_gib_server_is_16_gib():
    from flowgate.infra.process import command_limits

    assert command_limits.budget_auto_mb(28 * GIB) == 16384
    assert command_limits.budget_auto_mb(2 * GIB) == 1024
    assert command_limits.budget_auto_mb(0) is None


def test_the_seven_day_peak_keeps_the_highest_of_the_last_seven_days():
    from flowgate.infra.process import command_limits

    today = date(2000, 1, 20)
    command_limits.record_peak("test", 900, today - timedelta(days=8))
    command_limits.record_peak("test", 500, today - timedelta(days=2))
    command_limits.record_peak("test", 300, today)

    assert command_limits.peak_7d("test", today) == 500
    assert command_limits.peak_7d("test", today + timedelta(days=30)) is None


def test_the_status_answers_every_line_and_adds_up_the_reserved_ram(client):
    response = client.get("/api/v1/system/command-limits/status")

    body = response.json()
    assert response.status_code == 200
    assert [entry["line"] for entry in body["lines"]] == LINES
    for entry in body["lines"]:
        assert (entry["running"], entry["waiting"]) == (0, 0)
        assert entry["queue"] == {"waiting": [], "running": []}
    assert body["budget"]["limit_total_mb"] == sum(entry["ram_mb"] * entry["concurrency"] for entry in body["lines"])
    assert body["budget"]["applied"] is body["ram_limit"]["enforced"] and body["processors"] >= 1


def test_a_line_with_concurrency_zero_refuses_the_next_command_at_once(client, saved_values_apply, tmp_path):
    from flowgate.infra.process import command_queue

    client.patch("/api/v1/system/command-limits", json={"updates": {"command_test_concurrency": 0}})

    refused = command_queue.enqueue("test", ["flowgate-test-never-runs"], tmp_path)

    assert (refused["status"], refused["error_code"]) == ("failed", "command_disabled")
    status = by_line(client.get("/api/v1/system/command-limits/status").json())
    assert status["test"]["concurrency"] == 0 and status["test"]["waiting"] == 0


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_use_the_command_limits(client, api_client, saved_values_apply, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))
    before = stored_state(client)

    assert outsider.get("/api/v1/system/command-limits").status_code == 403
    assert outsider.patch("/api/v1/system/command-limits", json={"updates": {"command_wait_sec": 600}}).status_code == 403
    assert outsider.get("/api/v1/system/command-limits/status").status_code == 403
    assert stored_state(client) == before


def test_the_command_limits_require_signing_in(anon_client, api_client):
    garbage = api_client(token="not-a-token")

    assert anon_client.get("/api/v1/system/command-limits").status_code == 401
    assert anon_client.patch("/api/v1/system/command-limits", json={"updates": {"command_wait_sec": 600}}).status_code == 401
    assert anon_client.get("/api/v1/system/command-limits/status").status_code == 401
    assert garbage.get("/api/v1/system/command-limits").status_code == 401
