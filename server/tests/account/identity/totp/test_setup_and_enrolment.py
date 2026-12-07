"""Second factor set-up from the account, and the enrolment that the security policy asks for at sign-in."""
import re
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest

from flowgate.account.identity.auth import jwt_service

WRONG_CODE = "000000"
UNUSED_BACKUP_CODE = "AAAA-BBBB-CCCC"
BACKUP_CODE_FORMAT = re.compile(r"^[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$")


def credentials(user):
    return {"username": user["username"], "password": user["password"]}


def secret_of(setup_body) -> str:
    return parse_qs(urlparse(setup_body["qr_uri"]).query)["secret"][0]


def require_enrolment(client, **changes):
    """Make the policy ask everybody to enrol at once (no grace period)."""
    policy = {"tfa_scope": "all", "tfa_grace_days": 0, **changes}
    assert client.put("/api/v1/system/security", json=policy).status_code == 200


def factor_on(client, user) -> bool:
    """Whether the system user view shows a confirmed second factor."""
    return client.get(f"/api/v1/system/users/{user['user_id']}").json()["tfa_enabled"]


def sign_in_with_code(anon_client, user, secret):
    """Password sign-in followed by the current authenticator code; returns the final response."""
    step = anon_client.post("/auth/login", json=credentials(user)).json()
    return anon_client.post("/auth/totp/verify", json={"temp_token": step["temp_token"], "code": pyotp.TOTP(secret).now()})


def test_setup_returns_a_secret_and_ten_distinct_backup_codes(user_client):
    response = user_client.post("/auth/totp/setup")

    body = response.json()
    secret = secret_of(body)
    assert response.status_code == 200
    assert body["qr_uri"].startswith("otpauth://totp/") and "issuer=FlowGate" in body["qr_uri"]
    assert body["secret_masked"] == secret[:4] + "****"
    assert len(set(body["backup_codes"])) == 10
    assert all(BACKUP_CODE_FORMAT.match(code) for code in body["backup_codes"])


def test_setup_turns_the_second_factor_on(client, user_client, anon_client, user):
    secret = secret_of(user_client.post("/auth/totp/setup").json())

    asked = anon_client.post("/auth/login", json=credentials(user))
    confirmed = sign_in_with_code(anon_client, user, secret)

    assert asked.json()["totp_required"] is True
    assert confirmed.status_code == 200 and confirmed.json()["access_token"]
    assert factor_on(client, user) is True


def test_setup_without_a_session_is_refused(anon_client):
    response = anon_client.post("/auth/totp/setup")

    assert response.status_code == 401


def test_setup_with_a_temporary_token_is_refused(anon_client, user):
    token = jwt_service.create_temp_token(user["user_id"])[0]

    response = anon_client.post("/auth/totp/setup", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid authentication credentials"}


def test_setup_without_recovery_codes_policy_issues_none(client, user_client):
    assert client.put("/api/v1/system/security", json={"recovery_codes": False}).status_code == 200

    response = user_client.post("/auth/totp/setup")

    assert response.status_code == 200
    assert response.json()["backup_codes"] == []


def test_setting_up_again_replaces_the_secret_and_the_backup_codes(user_client, anon_client, user):
    first = user_client.post("/auth/totp/setup").json()
    second = user_client.post("/auth/totp/setup").json()
    step = anon_client.post("/auth/login", json=credentials(user)).json()

    old_code = anon_client.post("/auth/totp/verify", json={"temp_token": step["temp_token"], "code": pyotp.TOTP(secret_of(first)).now()})
    old_backup = anon_client.post("/auth/totp/backup", json={"temp_token": step["temp_token"], "backup_code": first["backup_codes"][0]})
    new_code = anon_client.post("/auth/totp/verify", json={"temp_token": step["temp_token"], "code": pyotp.TOTP(secret_of(second)).now()})
    new_backup = anon_client.post("/auth/totp/backup", json={"temp_token": step["temp_token"], "backup_code": second["backup_codes"][0]})

    assert secret_of(first) != secret_of(second)
    assert old_code.status_code == 401 and old_backup.status_code == 401
    assert new_code.status_code == 200 and new_backup.status_code == 200


def test_policy_makes_login_ask_for_enrolment_once_the_grace_period_is_over(client, anon_client, user):
    require_enrolment(client)

    response = anon_client.post("/auth/login", json=credentials(user))

    body = response.json()
    assert response.status_code == 200
    assert body == {"totp_setup_required": True, "temp_token": body["temp_token"]}


def test_policy_waits_for_the_grace_period_before_asking_for_enrolment(client, anon_client, user):
    require_enrolment(client, tfa_grace_days=7)

    response = anon_client.post("/auth/login", json=credentials(user))

    assert response.status_code == 200
    assert response.json()["access_token"] and "totp_setup_required" not in response.json()


@pytest.mark.parametrize("recovery,code_count,backup_status,backup_detail", [
    (True, 10, 401, "invalid_backup_code"),
    (False, 0, 403, "recovery_codes_disabled"),
], ids=["with-recovery-codes", "without-recovery-codes"])
def test_enrolment_is_saved_by_the_first_valid_code(client, anon_client, user, recovery, code_count, backup_status, backup_detail):
    require_enrolment(client, recovery_codes=recovery)
    step = anon_client.post("/auth/login", json=credentials(user)).json()

    enrol = anon_client.post("/auth/totp/enroll", json={"temp_token": step["temp_token"]})
    body = enrol.json()
    shown_but_unsaved = factor_on(client, user)
    confirmed = anon_client.post("/auth/totp/verify", json={"temp_token": body["temp_token"], "code": pyotp.TOTP(body["secret"]).now()})
    backup = anon_client.post("/auth/totp/backup", json={"temp_token": step["temp_token"], "backup_code": UNUSED_BACKUP_CODE})

    assert enrol.status_code == 200
    assert body["qr_uri"].startswith("otpauth://") and len(body["backup_codes"]) == code_count
    assert shown_but_unsaved is False
    assert confirmed.status_code == 200 and confirmed.json()["access_token"]
    assert factor_on(client, user) is True
    assert anon_client.post("/auth/login", json=credentials(user)).json()["totp_required"] is True
    assert backup.status_code == backup_status and backup.json() == {"detail": backup_detail}


def test_enrolment_is_not_saved_by_a_wrong_code(client, anon_client, user):
    require_enrolment(client)
    first_token = anon_client.post("/auth/login", json=credentials(user)).json()["temp_token"]
    body = anon_client.post("/auth/totp/enroll", json={"temp_token": first_token}).json()

    response = anon_client.post("/auth/totp/verify", json={"temp_token": body["temp_token"], "code": WRONG_CODE})
    next_login = anon_client.post("/auth/login", json=credentials(user))

    assert response.status_code == 401 and response.json() == {"detail": "invalid_code"}
    assert factor_on(client, user) is False
    assert next_login.json()["totp_setup_required"] is True


def test_interrupted_enrolment_saves_nothing_and_restarts_on_the_next_sign_in(client, anon_client, user):
    require_enrolment(client)
    uid = user["user_id"]
    step = anon_client.post("/auth/login", json=credentials(user)).json()

    # First attempt: the key and the codes are shown, then the person leaves without confirming a code.
    first = anon_client.post("/auth/totp/enroll", json={"temp_token": step["temp_token"]}).json()
    people = client.get("/api/v1/system/security").json()["people"]
    backup = anon_client.post("/auth/totp/backup", json={"temp_token": first["temp_token"], "backup_code": first["backup_codes"][0]})
    wrong = anon_client.post("/auth/totp/verify", json={"temp_token": first["temp_token"], "code": WRONG_CODE})
    assert len(first["backup_codes"]) == 10 and first["temp_token"] != step["temp_token"]
    assert factor_on(client, user) is False
    assert next(row for row in people if row["user_id"] == uid)["tfa_enabled"] is False
    assert backup.status_code == 409 and backup.json() == {"detail": "totp_not_enrolled"}
    assert wrong.status_code == 401 and factor_on(client, user) is False

    # Next sign-in asks for enrolment again (not for a code) and issues a new key.
    again = anon_client.post("/auth/login", json=credentials(user)).json()
    second = anon_client.post("/auth/totp/enroll", json={"temp_token": again["temp_token"]}).json()
    by_sign_in_token = anon_client.post("/auth/totp/verify", json={"temp_token": again["temp_token"], "code": pyotp.TOTP(second["secret"]).now()})
    by_abandoned_key = anon_client.post("/auth/totp/verify", json={"temp_token": second["temp_token"], "code": pyotp.TOTP(first["secret"]).now()})
    assert again == {"totp_setup_required": True, "temp_token": again["temp_token"]}
    assert second["secret"] != first["secret"]
    assert by_sign_in_token.status_code == 401 and by_abandoned_key.status_code == 401
    assert factor_on(client, user) is False

    # The new key confirms; from then on only the codes of this enrolment work.
    confirmed = anon_client.post("/auth/totp/verify", json={"temp_token": second["temp_token"], "code": pyotp.TOTP(second["secret"]).now()})
    asked = anon_client.post("/auth/login", json=credentials(user)).json()
    enrol_again = anon_client.post("/auth/totp/enroll", json={"temp_token": asked["temp_token"]})
    old_codes = anon_client.post("/auth/totp/backup", json={"temp_token": asked["temp_token"], "backup_code": first["backup_codes"][0]})
    new_codes = anon_client.post("/auth/totp/backup", json={"temp_token": asked["temp_token"], "backup_code": second["backup_codes"][0]})
    assert confirmed.status_code == 200 and confirmed.json()["access_token"]
    assert factor_on(client, user) is True
    assert asked == {"totp_required": True, "temp_token": asked["temp_token"]}
    assert enrol_again.status_code == 409 and enrol_again.json() == {"detail": "totp_already_enrolled"}
    assert old_codes.status_code == 401
    assert new_codes.status_code == 200 and new_codes.json()["access_token"]


def test_enrol_is_refused_for_a_user_who_already_has_a_factor(user_client, anon_client, user):
    assert user_client.post("/auth/totp/setup").status_code == 200
    token = anon_client.post("/auth/login", json=credentials(user)).json()["temp_token"]

    response = anon_client.post("/auth/totp/enroll", json={"temp_token": token})

    assert response.status_code == 409
    assert response.json() == {"detail": "totp_already_enrolled"}


def test_enrol_is_refused_when_the_policy_does_not_cover_the_user(user, anon_client):
    token = jwt_service.create_temp_token(user["user_id"])[0]

    response = anon_client.post("/auth/totp/enroll", json={"temp_token": token})

    assert response.status_code == 409
    assert response.json() == {"detail": "totp_not_required"}


def test_enrol_with_an_unusable_temporary_token_reports_it_as_expired(anon_client):
    response = anon_client.post("/auth/totp/enroll", json={"temp_token": "not-a-token"})

    assert response.status_code == 401
    assert response.json() == {"detail": "token_expired"}


def test_enrol_without_a_token_is_a_validation_error(anon_client):
    response = anon_client.post("/auth/totp/enroll", json={})

    assert response.status_code == 422
