"""Password sign-in, the failed-attempt lock and the end of it, token lifetimes and the sign-in options."""
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from config import settings
from flowgate.account.identity.auth import jwt_service

WRONG_PASSWORD = "Wrong-Passw0rd!"
GOOD, BAD = "good", "bad"
# Lock table for a limit of three failures: the attempts one person makes and the status each one gets.
LOCK_SEQUENCES = [
    pytest.param([BAD, BAD, GOOD], [400, 400, 200], id="below-the-limit-then-success"),
    pytest.param([BAD, BAD, BAD, GOOD], [400, 400, 400, 423], id="limit-reached-the-right-password-stays-locked"),
    pytest.param([BAD, BAD, BAD, BAD], [400, 400, 400, 423], id="limit-reached-another-failure-stays-locked"),
    pytest.param([BAD, BAD, GOOD, BAD, BAD, GOOD], [400, 400, 200, 400, 400, 200], id="success-resets-the-count"),
]
# Lock expiry table for a lock of five minutes: seconds after the third failure and the status the right password gets.
LOCK_EXPIRY = [
    pytest.param(1, 423, id="just-locked"),
    pytest.param(299, 423, id="one-second-before-the-end"),
    pytest.param(301, 200, id="just-after-the-end"),
    pytest.param(86400, 200, id="a-day-later"),
]
OS_ACCOUNT = {"name": "Os Person", "auth_source": "os", "username": "osperson"}


def credentials(user, **changes):
    return {"username": user["username"], "password": user["password"], **changes}


def set_policy(client, **policy):
    response = client.put("/api/v1/system/security", json=policy)
    assert response.status_code == 200, response.text


def fail_three_times(anon_client, user):
    return [anon_client.post("/auth/login", json=credentials(user, password=WRONG_PASSWORD)).status_code for _ in range(3)]


def test_valid_credentials_return_tokens_for_the_user(anon_client, user):
    response = anon_client.post("/auth/login", json=credentials(user))

    body = response.json()
    assert response.status_code == 200
    assert body["token_type"] == "bearer" and body["access_token"] and body["refresh_token"]
    assert body["first_login_required"] is False
    assert body["user"]["user_id"] == user["user_id"] and body["user"]["username"] == user["username"]
    assert body["user"]["auth_source"] == "local"


def test_email_stands_in_for_the_username(anon_client, user):
    response = anon_client.post("/auth/login", json=credentials(user, username=f"{user['username']}@example.test"))

    assert response.status_code == 200
    assert response.json()["user"]["user_id"] == user["user_id"]


def test_issued_access_token_opens_a_protected_route(anon_client, user):
    token = anon_client.post("/auth/login", json=credentials(user)).json()["access_token"]

    response = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json()["user_id"] == user["user_id"]


def test_issued_tokens_live_as_long_as_configured(anon_client, user):
    body = anon_client.post("/auth/login", json=credentials(user)).json()

    access = jwt.decode(body["access_token"], options={"verify_signature": False})
    refresh = jwt.decode(body["refresh_token"], options={"verify_signature": False})

    assert access["exp"] - access["iat"] == int(settings.ACCESS_TOKEN_EXPIRE_MINUTES) * 60
    assert refresh["exp"] - refresh["iat"] == jwt_service.REFRESH_TOKEN_EXPIRE_DAYS * 86400


@pytest.mark.parametrize("changes", [{"password": WRONG_PASSWORD}, {"username": "nobody-here"}],
                         ids=["wrong-password", "unknown-user"])
def test_bad_credentials_are_refused_with_one_code(anon_client, user, changes):
    response = anon_client.post("/auth/login", json=credentials(user, **changes))

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}


@pytest.mark.parametrize("payload", [{"username": "someone"}, {"password": "x"}, {}], ids=["no-password", "no-username", "empty"])
def test_login_without_a_required_field_is_a_validation_error(anon_client, payload):
    response = anon_client.post("/auth/login", json=payload)

    assert response.status_code == 422


def test_disabled_account_cannot_sign_in(client, anon_client, user):
    disabled = client.patch(f"/api/v1/users/{user['user_id']}", json={"is_active": 0})

    response = anon_client.post("/auth/login", json=credentials(user))

    assert disabled.status_code == 200
    assert response.status_code == 403
    assert response.json() == {"detail": "account_inactive"}


def test_a_successful_sign_in_records_the_last_login(client, anon_client, user):
    detail = f"/api/v1/system/users/{user['user_id']}"
    refused = anon_client.post("/auth/login", json=credentials(user, password=WRONG_PASSWORD))
    before = client.get(detail).json()["last_login_at"]

    signed_in = anon_client.post("/auth/login", json=credentials(user))

    assert refused.status_code == 400 and signed_in.status_code == 200
    assert not before
    assert client.get(detail).json()["last_login_at"]


@pytest.mark.parametrize("attempts,statuses", LOCK_SEQUENCES)
def test_failed_attempts_follow_the_lock_table(client, anon_client, user, attempts, statuses):
    set_policy(client, lock_attempts=3)
    passwords = {GOOD: user["password"], BAD: WRONG_PASSWORD}

    results = [anon_client.post("/auth/login", json=credentials(user, password=passwords[kind])) for kind in attempts]

    assert [result.status_code for result in results] == statuses


def test_the_lock_lasts_as_long_as_the_policy_says(client, anon_client, user):
    set_policy(client, lock_attempts=3, lock_minutes=5)
    failures = [anon_client.post("/auth/login", json=credentials(user, password=WRONG_PASSWORD)).status_code
                for _ in range(3)]

    locked = anon_client.post("/auth/login", json=credentials(user))

    detail = locked.json()["detail"]
    remaining = datetime.fromisoformat(detail["locked_until"]) - datetime.now(timezone.utc)
    assert failures == [400, 400, 400]
    assert locked.status_code == 423 and detail["code"] == "account_locked"
    assert timedelta(minutes=3) < remaining <= timedelta(minutes=5)


def test_user_with_a_second_factor_gets_a_temporary_token_instead_of_tokens(user_client, anon_client, user):
    assert user_client.post("/auth/totp/setup").status_code == 200

    response = anon_client.post("/auth/login", json=credentials(user))

    body = response.json()
    assert response.status_code == 200
    assert body["totp_required"] is True and body["temp_token"]
    assert "access_token" not in body


def test_os_account_cannot_sign_in_with_the_password_route(client, anon_client):
    assert client.post("/api/v1/system/users", json=OS_ACCOUNT).status_code == 201

    response = anon_client.post("/auth/login", json={"username": "osperson", "password": WRONG_PASSWORD})

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}


def test_login_options_offer_os_login_by_default_as_a_flag(anon_client):
    response = anon_client.get("/auth/login-options")

    assert response.status_code == 200
    assert isinstance(response.json()["os_login"], bool)


def test_login_options_hide_os_login_when_the_policy_turns_it_off(client, anon_client):
    set_policy(client, os_login_enabled=False)

    response = anon_client.get("/auth/login-options")

    assert response.status_code == 200
    assert response.json() == {"os_login": False, "admin_setup_failed": False}


@pytest.mark.parametrize("seconds,status", LOCK_EXPIRY)
def test_the_lock_ends_when_its_time_is_over(client, anon_client, wall_clock, user, seconds, status):
    set_policy(client, lock_attempts=3, lock_minutes=5)
    assert fail_three_times(anon_client, user) == [400, 400, 400]

    wall_clock.advance(seconds)
    response = anon_client.post("/auth/login", json=credentials(user))

    assert response.status_code == status
    if status == 200:
        assert response.json()["user"]["user_id"] == user["user_id"] and response.json()["access_token"]
    else:
        assert response.json()["detail"]["code"] == "account_locked"


def test_signing_in_after_the_lock_ended_restores_the_whole_allowance(client, anon_client, wall_clock, user):
    set_policy(client, lock_attempts=3, lock_minutes=5)
    fail_three_times(anon_client, user)
    wall_clock.advance(minutes=6)
    recovered = anon_client.post("/auth/login", json=credentials(user))

    again = [anon_client.post("/auth/login", json=credentials(user, password=WRONG_PASSWORD)).status_code for _ in range(4)]

    assert recovered.status_code == 200
    assert again == [400, 400, 400, 423]


def test_a_wrong_password_after_the_lock_ended_locks_again_at_once(client, anon_client, wall_clock, user):
    set_policy(client, lock_attempts=3, lock_minutes=5)
    fail_three_times(anon_client, user)
    wall_clock.advance(minutes=6)

    wrong = anon_client.post("/auth/login", json=credentials(user, password=WRONG_PASSWORD))
    right = anon_client.post("/auth/login", json=credentials(user))

    assert wrong.status_code == 400
    assert right.status_code == 423 and right.json()["detail"]["code"] == "account_locked"
