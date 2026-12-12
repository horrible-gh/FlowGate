"""System > Security policy."""
import pytest


def test_the_policy_starts_from_the_defaults_and_lists_who_is_covered(client, user):
    response = client.get("/api/v1/system/security")

    body = response.json()
    assert response.status_code == 200
    assert {key: body["policy"][key] for key in ("tfa_scope", "tfa_grace_days", "recovery_codes", "password_min_length",
                                                  "lock_attempts", "lock_minutes", "idle_timeout", "logout_on_tighten")} == {
        "tfa_scope": "off", "tfa_grace_days": 7, "recovery_codes": True, "password_min_length": 12,
        "lock_attempts": 5, "lock_minutes": 15, "idle_timeout": "7d", "logout_on_tighten": False}
    assert user["user_id"] in {row["user_id"] for row in body["people"]}


def test_the_coverage_lists_active_people_with_their_second_factor(client, user_client, user, admin_user):
    assert user_client.post("/auth/totp/setup").status_code == 200

    people = {row["user_id"]: row for row in client.get("/api/v1/system/security").json()["people"]}
    client.patch(f"/api/v1/users/{user['user_id']}", json={"is_active": 0})
    after = client.get("/api/v1/system/security")

    assert people[user["user_id"]]["tfa_enabled"] is True and people[admin_user["user_id"]]["tfa_enabled"] is False
    assert people[admin_user["user_id"]]["is_admin"] is True
    assert user["user_id"] not in {row["user_id"] for row in after.json()["people"]}


def test_a_partial_update_changes_only_the_given_keys(client):
    response = client.put("/api/v1/system/security", json={"lock_attempts": 3, "idle_timeout": "2h"})

    body = response.json()
    assert response.status_code == 200
    assert body["policy"]["lock_attempts"] == 3 and body["policy"]["idle_timeout"] == "2h"
    assert body["policy"]["lock_minutes"] == 15 and body["signed_out"] == 0
    assert client.get("/api/v1/system/security").json()["policy"]["lock_attempts"] == 3


def test_an_empty_update_changes_nothing(client):
    before = client.get("/api/v1/system/security").json()["policy"]

    response = client.put("/api/v1/system/security", json={})

    assert response.status_code == 200
    assert response.json()["policy"] == before and response.json()["signed_out"] == 0


@pytest.mark.parametrize("key,value", [("os_login_enabled", False), ("recovery_codes", False), ("logout_on_tighten", True),
                                       ("tfa_grace_days", 0), ("password_min_length", 8), ("lock_minutes", 60),
                                       ("lock_attempts", 10), ("idle_timeout", "30m")])
def test_every_kind_of_setting_can_be_saved_and_read_back(client, key, value):
    response = client.put("/api/v1/system/security", json={key: value})

    assert response.status_code == 200
    assert response.json()["policy"][key] == value
    assert client.get("/api/v1/system/security").json()["policy"][key] == value


def test_widening_the_two_factor_scope_stamps_the_change_time(client):
    response = client.put("/api/v1/system/security", json={"tfa_scope": "admin"})

    assert response.status_code == 200
    assert response.json()["policy"]["tfa_policy_changed_at"]


def test_widening_the_scope_with_sign_out_on_ends_sessions_of_people_without_a_factor(client, user_client):
    response = client.put("/api/v1/system/security", json={"logout_on_tighten": True, "tfa_scope": "all"})

    assert response.status_code == 200
    assert response.json()["signed_out"] >= 2
    assert user_client.get("/auth/me").status_code == 401


@pytest.mark.parametrize("before,after,signs_out", [
    ("off", "admin", True), ("off", "all", True), ("admin", "all", True),
    ("all", "admin", False), ("all", "off", False), ("admin", "off", False), ("admin", "admin", False),
])
def test_scope_transitions_sign_out_only_when_the_scope_widens(client, user, before, after, signs_out):
    assert client.put("/api/v1/system/security", json={"tfa_scope": before}).status_code == 200

    response = client.put("/api/v1/system/security", json={"tfa_scope": after, "logout_on_tighten": True})

    assert response.status_code == 200
    assert response.json()["policy"]["tfa_scope"] == after
    assert (response.json()["signed_out"] > 0) is signs_out


@pytest.mark.parametrize("body", [{"lock_attempts": 4}, {"tfa_scope": "everyone"}, {"recovery_codes": "maybe"}, {"unknown": 1}],
                         ids=["bad-choice", "bad-scope", "not-boolean", "extra-field"])
def test_an_invalid_update_is_a_validation_error_and_saves_nothing(client, body):
    before = client.get("/api/v1/system/security").json()["policy"]

    response = client.put("/api/v1/system/security", json=body)

    assert response.status_code == 422
    assert client.get("/api/v1/system/security").json()["policy"] == before


def test_the_policy_is_for_administrators_only(client, user_client, anon_client):
    read = user_client.get("/api/v1/system/security")
    write = user_client.put("/api/v1/system/security", json={"lock_attempts": 3})
    anonymous = anon_client.get("/api/v1/system/security")

    assert (read.status_code, write.status_code, anonymous.status_code) == (403, 403, 401)
    assert user_client.get("/auth/me").status_code == 200
    assert client.get("/api/v1/system/security").json()["policy"]["lock_attempts"] == 5
