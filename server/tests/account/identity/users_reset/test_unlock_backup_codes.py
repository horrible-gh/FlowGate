"""Unlocking a locked user, and the backup codes of the signed-in user."""
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest

WRONG_CODE = "000000"


def credentials(user, **changes) -> dict:
    return {"username": user["username"], "password": user["password"], **changes}


def lock_after(client, attempts):
    assert client.put("/api/v1/system/security", json={"lock_attempts": attempts}).status_code == 200


def enrol(user_client) -> str:
    """Set up the second factor and return the secret from the provisioning URI the user is shown."""
    response = user_client.post("/auth/totp/setup")
    assert response.status_code == 200, response.text
    return parse_qs(urlparse(response.json()["qr_uri"]).query)["secret"][0]


def temp_token(anon_client, user) -> str:
    """The temporary token the sign-in of a user with a second factor returns."""
    response = anon_client.post("/auth/login", json=credentials(user))
    assert response.status_code == 200 and response.json()["totp_required"] is True, response.text
    return response.json()["temp_token"]


def test_unlock_clears_a_locked_code_check(client, user_client, anon_client, user):
    secret = enrol(user_client)
    lock_after(client, 3)
    token = temp_token(anon_client, user)
    for _ in range(3):
        anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": WRONG_CODE})
    locked = anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": pyotp.TOTP(secret).now()})

    response = client.post(f"/api/v1/users/{user['user_id']}/unlock")

    assert locked.status_code == 423
    assert response.status_code == 200
    assert response.json() == {"detail": "unlocked"}
    assert anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": pyotp.TOTP(secret).now()}).status_code == 200


def test_unlock_of_a_user_who_is_not_locked_changes_nothing(client, anon_client, user):
    response = client.post(f"/api/v1/users/{user['user_id']}/unlock")

    assert response.status_code == 200
    assert response.json() == {"detail": "unlocked"}
    assert anon_client.post("/auth/login", json=credentials(user)).status_code == 200


@pytest.mark.xfail(strict=True, reason="server bug: unlock_user clears only the TOTP lock columns, a password-locked user stays locked")
def test_unlock_lets_a_password_locked_user_sign_in_again(client, anon_client, user):
    lock_after(client, 3)
    for _ in range(3):
        anon_client.post("/auth/login", json=credentials(user, password="Wrong-Passw0rd!"))
    assert anon_client.post("/auth/login", json=credentials(user)).status_code == 423

    unlocked = client.post(f"/api/v1/users/{user['user_id']}/unlock")

    assert unlocked.status_code == 200
    assert anon_client.post("/auth/login", json=credentials(user)).status_code == 200


def test_unlock_of_a_missing_user_is_not_found(client):
    response = client.post("/api/v1/users/no-such-user/unlock")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


def test_unlock_is_refused_for_a_member_without_system_rights(user_client, admin_user):
    response = user_client.post(f"/api/v1/users/{admin_user['user_id']}/unlock")

    assert response.status_code == 403


def test_backup_code_status_counts_issued_and_used_codes(user_client, anon_client, user):
    assert user_client.get("/api/v1/me/backup-codes").json() == {"total": 0, "used": 0, "unused": 0, "last_created": None}
    codes = user_client.post("/auth/totp/setup").json()["backup_codes"]
    anon_client.post("/auth/totp/backup", json={"temp_token": temp_token(anon_client, user), "backup_code": codes[0]})

    response = user_client.get("/api/v1/me/backup-codes")

    body = response.json()
    assert response.status_code == 200
    assert (body["total"], body["used"], body["unused"]) == (10, 1, 9) and body["last_created"]


def test_backup_code_status_without_a_session_is_refused(anon_client):
    response = anon_client.get("/api/v1/me/backup-codes")

    assert response.status_code == 401


def test_regenerating_backup_codes_replaces_the_old_ones(user_client, anon_client, user):
    old = user_client.post("/auth/totp/setup").json()["backup_codes"]

    response = user_client.post("/api/v1/me/backup-codes")

    body = response.json()
    assert response.status_code == 200
    assert len(body["codes"]) == 10 and set(body["codes"]).isdisjoint(old) and body["warning"]
    stale = anon_client.post("/auth/totp/backup", json={"temp_token": temp_token(anon_client, user), "backup_code": old[0]})
    fresh = anon_client.post("/auth/totp/backup", json={"temp_token": temp_token(anon_client, user), "backup_code": body["codes"][0]})
    assert stale.status_code == 401 and fresh.status_code == 200


def test_regenerating_backup_codes_without_a_session_is_refused(anon_client):
    response = anon_client.post("/api/v1/me/backup-codes")

    assert response.status_code == 401
