"""Backup codes: issued at set-up, each valid once, refused when the policy switches them off, counted by the lock."""
import pyotp
import pytest

from flowgate.account.identity.auth import jwt_service

UNUSED_BACKUP_CODE = "AAAA-BBBB-CCCC"


def credentials(user):
    return {"username": user["username"], "password": user["password"]}


@pytest.fixture
def enrolled(user_client, user):
    """The user with a second factor set up, and the backup codes shown at set-up."""
    response = user_client.post("/auth/totp/setup")
    assert response.status_code == 200, response.text
    return {"user": user, "backup_codes": response.json()["backup_codes"], "qr_uri": response.json()["qr_uri"]}


@pytest.fixture
def pending_token(anon_client, enrolled):
    """The temporary token that a password sign-in of the enrolled user hands out."""
    step = anon_client.post("/auth/login", json=credentials(enrolled["user"]))
    assert step.status_code == 200 and step.json()["totp_required"] is True, step.text
    return step.json()["temp_token"]


def test_backup_code_signs_in_once_and_the_others_stay_valid(anon_client, enrolled, pending_token):
    first_code, second_code = enrolled["backup_codes"][:2]

    first = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": first_code})
    again = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": first_code})
    second = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": second_code})

    assert first.status_code == 200 and first.json()["access_token"]
    assert again.status_code == 401
    assert again.json() == {"detail": "invalid_backup_code"}
    assert second.status_code == 200


def test_wrong_backup_code_is_refused_and_spends_nothing(anon_client, enrolled, pending_token):
    wrong = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": UNUSED_BACKUP_CODE})
    real = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": enrolled["backup_codes"][0]})

    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "invalid_backup_code"}
    assert real.status_code == 200


def test_backup_code_is_refused_when_recovery_codes_are_off(client, anon_client, enrolled, pending_token):
    assert client.put("/api/v1/system/security", json={"recovery_codes": False}).status_code == 200

    response = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": enrolled["backup_codes"][0]})

    assert response.status_code == 403
    assert response.json() == {"detail": "recovery_codes_disabled"}


def test_backup_code_cannot_stand_in_before_a_factor_is_confirmed(user, anon_client):
    token = jwt_service.create_temp_token(user["user_id"])[0]

    response = anon_client.post("/auth/totp/backup", json={"temp_token": token, "backup_code": UNUSED_BACKUP_CODE})

    assert response.status_code == 409
    assert response.json() == {"detail": "totp_not_enrolled"}


def test_backup_without_a_code_is_a_validation_error(anon_client):
    response = anon_client.post("/auth/totp/backup", json={"temp_token": "x"})

    assert response.status_code == 422


def test_wrong_backup_codes_lock_the_code_check_too(client, anon_client, enrolled, pending_token):
    secret = enrolled["qr_uri"].split("secret=", 1)[1].split("&", 1)[0]
    assert client.put("/api/v1/system/security", json={"lock_attempts": 3}).status_code == 200
    body = {"temp_token": pending_token, "backup_code": UNUSED_BACKUP_CODE}

    failures = [anon_client.post("/auth/totp/backup", json=body).status_code for _ in range(3)]
    locked_backup = anon_client.post("/auth/totp/backup", json={**body, "backup_code": enrolled["backup_codes"][0]})
    locked_code = anon_client.post("/auth/totp/verify", json={"temp_token": pending_token, "code": pyotp.TOTP(secret).now()})

    assert failures == [401, 401, 401]
    assert locked_backup.status_code == 423 and locked_backup.json()["detail"]["code"] == "account_locked"
    assert locked_code.status_code == 423 and locked_code.json()["detail"]["code"] == "account_locked"
