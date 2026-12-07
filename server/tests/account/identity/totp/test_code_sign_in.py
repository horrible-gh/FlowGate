"""Signing in with an authenticator code, and the temporary-token checks that all second-factor routes share."""
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest

from flowgate.account.identity.auth import jwt_service

WRONG_CODE = "000000"
UNUSED_BACKUP_CODE = "AAAA-BBBB-CCCC"


def credentials(user):
    return {"username": user["username"], "password": user["password"]}


def secret_of(setup_body) -> str:
    """The authenticator secret that the set-up response carries inside its provisioning URI."""
    return parse_qs(urlparse(setup_body["qr_uri"]).query)["secret"][0]


@pytest.fixture
def enrolled(client, user_client, user):
    """The user with a second factor set up. Recovery codes are off, which keeps set-up fast (no bcrypt hashes)."""
    assert client.put("/api/v1/system/security", json={"recovery_codes": False}).status_code == 200
    response = user_client.post("/auth/totp/setup")
    assert response.status_code == 200, response.text
    return {"user": user, "secret": secret_of(response.json())}


@pytest.fixture
def pending_token(anon_client, enrolled):
    """The temporary token that a password sign-in of the enrolled user hands out."""
    step = anon_client.post("/auth/login", json=credentials(enrolled["user"]))
    assert step.status_code == 200 and step.json()["totp_required"] is True, step.text
    return step.json()["temp_token"]


def test_valid_code_completes_the_sign_in(anon_client, enrolled, pending_token):
    response = anon_client.post("/auth/totp/verify", json={"temp_token": pending_token, "code": pyotp.TOTP(enrolled["secret"]).now()})

    body = response.json()
    assert response.status_code == 200
    assert body["access_token"] and body["refresh_token"] and body["user"]["user_id"] == enrolled["user"]["user_id"]
    opened = anon_client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert opened.status_code == 200


def test_login_page_path_verifies_the_same_way(anon_client, enrolled, pending_token):
    response = anon_client.post("/auth/totp", json={"temp_token": pending_token, "code": pyotp.TOTP(enrolled["secret"]).now()})

    assert response.status_code == 200
    assert response.json()["access_token"]


def test_login_page_path_refuses_what_the_long_path_refuses(anon_client, enrolled, pending_token):
    wrong = anon_client.post("/auth/totp", json={"temp_token": pending_token, "code": WRONG_CODE})
    unusable = anon_client.post("/auth/totp", json={"temp_token": "not-a-token", "code": WRONG_CODE})
    missing = anon_client.post("/auth/totp", json={"temp_token": pending_token})

    assert wrong.status_code == 401 and wrong.json() == {"detail": "invalid_code"}
    assert unusable.status_code == 401 and unusable.json() == {"detail": "token_expired"}
    assert missing.status_code == 422


def test_wrong_code_is_refused(anon_client, pending_token):
    response = anon_client.post("/auth/totp/verify", json={"temp_token": pending_token, "code": WRONG_CODE})

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_code"}


@pytest.mark.parametrize("token", ["not-a-token", ""], ids=["garbage", "empty"])
def test_unusable_temporary_token_is_reported_as_expired(anon_client, token):
    verify = anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": WRONG_CODE})
    backup = anon_client.post("/auth/totp/backup", json={"temp_token": token, "backup_code": UNUSED_BACKUP_CODE})

    assert verify.status_code == 401 and verify.json() == {"detail": "token_expired"}
    assert backup.status_code == 401 and backup.json() == {"detail": "token_expired"}


def test_access_token_is_not_accepted_as_a_temporary_token(user_client, anon_client):
    access = user_client.token

    verify = anon_client.post("/auth/totp/verify", json={"temp_token": access, "code": WRONG_CODE})
    backup = anon_client.post("/auth/totp/backup", json={"temp_token": access, "backup_code": UNUSED_BACKUP_CODE})
    enrol = anon_client.post("/auth/totp/enroll", json={"temp_token": access})

    assert [response.status_code for response in (verify, backup, enrol)] == [401, 401, 401]
    assert [response.json() for response in (verify, backup, enrol)] == [{"detail": "token_expired"}] * 3


def test_verify_without_a_code_is_a_validation_error(anon_client):
    response = anon_client.post("/auth/totp/verify", json={"temp_token": "x"})

    assert response.status_code == 422


def test_temporary_token_of_a_disabled_account_is_refused_everywhere(client, anon_client, enrolled, pending_token):
    uid = enrolled["user"]["user_id"]
    assert client.post(f"/api/v1/system/users/{uid}/disable").status_code == 200

    verify = anon_client.post("/auth/totp/verify", json={"temp_token": pending_token, "code": pyotp.TOTP(enrolled["secret"]).now()})
    backup = anon_client.post("/auth/totp/backup", json={"temp_token": pending_token, "backup_code": UNUSED_BACKUP_CODE})
    enrol = anon_client.post("/auth/totp/enroll", json={"temp_token": pending_token})

    assert [response.status_code for response in (verify, backup, enrol)] == [403, 403, 403]
    assert [response.json() for response in (verify, backup, enrol)] == [{"detail": "account_inactive"}] * 3


def test_temporary_token_of_a_user_without_a_factor_confirms_nothing(anon_client, user):
    token = jwt_service.create_temp_token(user["user_id"])[0]

    response = anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": WRONG_CODE})
    signed_in = anon_client.post("/auth/login", json=credentials(user))

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_code"}
    assert "access_token" in signed_in.json()

