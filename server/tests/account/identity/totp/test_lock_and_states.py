"""The code check's lock, the second-factor state table and the secret encryption."""
import base64
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest

from flowgate.account.identity.auth import totp_service

WRONG_CODE = "000000"
RIGHT, WRONG = "right", "wrong"
# Lock table for a limit of three failures: the codes one person sends and the status each one gets.
CODE_SEQUENCES = [
    pytest.param([WRONG, WRONG, RIGHT], [401, 401, 200], id="below-the-limit-then-success"),
    pytest.param([WRONG, WRONG, WRONG, RIGHT], [401, 401, 401, 423], id="limit-reached-the-right-code-stays-locked"),
    pytest.param([WRONG, WRONG, WRONG, WRONG], [401, 401, 401, 423], id="limit-reached-another-failure-stays-locked"),
    pytest.param([WRONG, WRONG, RIGHT, WRONG, WRONG, RIGHT], [401, 401, 200, 401, 401, 200], id="success-resets-the-count"),
]
# Second-factor state table (before, action, after). States: off (no factor), on, locked (too many wrong codes).
START = {"off": [], "on": ["setup"], "locked": ["setup", "wrong_codes"]}
TRANSITIONS = [
    ("off", "setup", "on"),
    ("on", "setup", "on"),
    ("on", "right-code", "on"),
    ("on", "reset", "off"),
    ("off", "reset", "off"),
    ("on", "wrong-codes", "locked"),
    ("locked", "wrong-codes", "locked"),
    ("locked", "right-code", "locked"),  # forbidden: a right code does not lift the lock
    ("locked", "setup", "locked"),  # forbidden: setting up again does not lift the lock
    ("locked", "reset", "off"),  # recovery: the administrator's reset lifts the lock
]


def credentials(user):
    return {"username": user["username"], "password": user["password"]}


def secret_of(setup_body) -> str:
    return parse_qs(urlparse(setup_body["qr_uri"]).query)["secret"][0]


class Factor:
    """One user's second factor, driven only through public routes; ``state`` reads it back by signing in."""

    def __init__(self, admin_client, user_client, anon_client, user):
        self.admin, self.owner, self.anon, self.user, self.secret = admin_client, user_client, anon_client, user, None

    def setup(self):
        response = self.owner.post("/auth/totp/setup")
        assert response.status_code == 200, response.text
        self.secret = secret_of(response.json())

    def reset(self):
        response = self.admin.post(f"/api/v1/system/users/{self.user['user_id']}/tfa-reset")
        assert response.status_code == 200, response.text
        self.secret = None

    def temp_token(self):
        return self.anon.post("/auth/login", json=credentials(self.user)).json()["temp_token"]

    def wrong_codes(self):
        token = self.temp_token()
        for _ in range(3):
            self.anon.post("/auth/totp/verify", json={"temp_token": token, "code": WRONG_CODE})

    def right_code(self):
        return self.anon.post("/auth/totp/verify", json={"temp_token": self.temp_token(), "code": pyotp.TOTP(self.secret).now()})

    def state(self):
        step = self.anon.post("/auth/login", json=credentials(self.user)).json()
        if "access_token" in step:
            return "off"
        code = pyotp.TOTP(self.secret).now()
        response = self.anon.post("/auth/totp/verify", json={"temp_token": step["temp_token"], "code": code})
        return {200: "on", 423: "locked"}[response.status_code]


@pytest.fixture
def factor(client, user_client, anon_client, user):
    """A user who can set up a factor; three wrong codes lock it; recovery codes are off to keep set-up fast."""
    assert client.put("/api/v1/system/security", json={"lock_attempts": 3, "recovery_codes": False}).status_code == 200
    return Factor(client, user_client, anon_client, user)


@pytest.mark.parametrize("attempts,statuses", CODE_SEQUENCES)
def test_wrong_codes_follow_the_lock_table(anon_client, factor, attempts, statuses):
    factor.setup()
    token = factor.temp_token()
    right = pyotp.TOTP(factor.secret).now()

    results = [anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": right if kind == RIGHT else WRONG_CODE})
               for kind in attempts]

    assert [result.status_code for result in results] == statuses


def test_the_code_lock_lasts_as_long_as_the_policy_says(client, anon_client, factor):
    assert client.put("/api/v1/system/security", json={"lock_minutes": 5}).status_code == 200
    factor.setup()
    token = factor.temp_token()
    failures = [anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": WRONG_CODE}).status_code
                for _ in range(3)]

    locked = anon_client.post("/auth/totp/verify", json={"temp_token": token, "code": pyotp.TOTP(factor.secret).now()})

    detail = locked.json()["detail"]
    remaining = datetime.fromisoformat(detail["locked_until"]) - datetime.now(timezone.utc)
    assert failures == [401, 401, 401]
    assert locked.status_code == 423 and detail["code"] == "account_locked"
    assert timedelta(minutes=3) < remaining <= timedelta(minutes=5)


@pytest.mark.parametrize("before,action,after", TRANSITIONS)
def test_second_factor_follows_the_state_table(factor, before, action, after):
    for step in START[before]:
        getattr(factor, step)()
    assert factor.state() == before

    getattr(factor, action.replace("-", "_"))()

    assert factor.state() == after


def test_a_locked_factor_recovers_through_a_reset_and_a_new_set_up(factor):
    factor.setup()
    factor.wrong_codes()
    locked = factor.state()

    factor.reset()
    after_reset = factor.state()
    factor.setup()

    assert (locked, after_reset, factor.state()) == ("locked", "off", "on")


def test_secret_encryption_round_trips_with_a_fresh_nonce_each_time():
    secret = "JBSWY3DPEHPK3PXP"

    first, second = totp_service.encrypt_totp_secret(secret), totp_service.encrypt_totp_secret(secret)

    assert first != secret and first != second
    assert totp_service.decrypt_totp_secret(first) == secret
    assert totp_service.verify_totp_code(first, pyotp.TOTP(secret).now()) is True
    assert totp_service.verify_totp_code(first, WRONG_CODE) is False


def test_decryption_falls_back_to_the_previous_key_only_when_it_is_configured(monkeypatch):
    key_a, key_b = (base64.b64encode(byte * 32).decode() for byte in (b"A", b"B"))
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY", key_a)
    encrypted = totp_service.encrypt_totp_secret("MYSECRET")

    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY", key_b)
    monkeypatch.delenv("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", raising=False)
    with pytest.raises(ValueError):
        totp_service.decrypt_totp_secret(encrypted)
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY_PREV", key_a)

    assert totp_service.decrypt_totp_secret(encrypted) == "MYSECRET"


def test_encrypting_without_a_key_names_the_missing_setting(monkeypatch):
    monkeypatch.delenv("FLOWGATE_TOTP_ENCRYPT_KEY", raising=False)

    with pytest.raises(RuntimeError, match="FLOWGATE_TOTP_ENCRYPT_KEY"):
        totp_service.encrypt_totp_secret("TESTSECRET")
