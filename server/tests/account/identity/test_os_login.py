"""POST /auth/os-login against a host sign-in stand-in: success, the second factor, the lock and the host's failures."""
import platform
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest

from flowgate.account.identity.auth import os_auth

OS_ACCOUNT = {"name": "Os Person", "auth_source": "os", "username": "osperson"}
HOST_PASSWORD = "host-secret"
WRONG_PASSWORD = "Wrong-Passw0rd!"


def os_credentials(password=HOST_PASSWORD, username="osperson"):
    return {"username": username, "password": password}


def bearer(response):
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def skip_on_windows():
    if platform.system() == "Windows":
        pytest.skip("Windows account names have their own rules")


def set_policy(client, **policy):
    response = client.put("/api/v1/system/security", json=policy)
    assert response.status_code == 200, response.text


@pytest.fixture
def os_person(client, os_host):
    """A registered OS account that the host knows, with the password the host accepts."""
    created = client.post("/api/v1/system/users", json=OS_ACCOUNT)
    assert created.status_code == 201, created.text
    os_host.accept(OS_ACCOUNT["username"], HOST_PASSWORD)
    return created.json()["user"]


def test_the_host_accepting_a_registered_account_returns_tokens(anon_client, os_person, os_host):
    response = anon_client.post("/auth/os-login", json=os_credentials())

    body = response.json()
    assert response.status_code == 200
    assert body["token_type"] == "bearer" and body["access_token"] and body["refresh_token"]
    assert body["user"]["user_id"] == os_person["user_id"] and body["user"]["auth_source"] == "os"
    assert os_host.calls == ["osperson"]
    opened = anon_client.get("/auth/me", headers=bearer(response))
    assert opened.status_code == 200 and opened.json()["auth_source"] == "os"


def test_a_successful_os_sign_in_records_the_last_login(client, anon_client, os_person):
    detail = f"/api/v1/system/users/{os_person['user_id']}"
    before = client.get(detail).json()["last_login_at"]

    signed_in = anon_client.post("/auth/os-login", json=os_credentials())

    assert signed_in.status_code == 200
    assert not before
    assert client.get(detail).json()["last_login_at"]


def test_the_account_name_is_trimmed_before_it_reaches_the_host(anon_client, os_person, os_host):
    response = anon_client.post("/auth/os-login", json=os_credentials(username="  osperson  "))

    assert response.status_code == 200
    assert os_host.calls == ["osperson"]


def test_a_host_account_without_a_registration_gets_no_session(client, anon_client, os_host):
    os_host.accept("stranger", HOST_PASSWORD)

    response = anon_client.post("/auth/os-login", json=os_credentials(username="stranger"))

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}
    assert os_host.calls == ["stranger"]
    assert anon_client.post("/auth/login", json=os_credentials(username="stranger")).status_code == 400


def test_the_host_refusing_the_password_is_an_invalid_credential(anon_client, os_person, os_host):
    response = anon_client.post("/auth/os-login", json=os_credentials(password=WRONG_PASSWORD))

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}
    assert os_host.calls == ["osperson"]


def test_failed_os_logins_of_a_registered_account_lock_it(client, anon_client, os_person, os_host):
    set_policy(client, lock_attempts=3)

    failures = [anon_client.post("/auth/os-login", json=os_credentials(password=WRONG_PASSWORD)).status_code for _ in range(3)]
    locked = anon_client.post("/auth/os-login", json=os_credentials())

    assert failures == [400, 400, 400]
    assert locked.status_code == 423 and locked.json()["detail"]["code"] == "account_locked"
    assert len(os_host.calls) == 3


def test_a_disabled_os_account_is_refused_after_the_host_accepted_it(client, anon_client, os_person):
    assert client.patch(f"/api/v1/users/{os_person['user_id']}", json={"is_active": 0}).status_code == 200

    response = anon_client.post("/auth/os-login", json=os_credentials())

    assert response.status_code == 403
    assert response.json() == {"detail": "account_inactive"}


def test_os_login_does_not_take_the_password_of_a_password_account(anon_client, user, os_host):
    os_host.accept(user["username"], user["password"])

    response = anon_client.post("/auth/os-login", json={"username": user["username"], "password": user["password"]})

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}


def test_an_os_account_with_a_second_factor_gets_a_temporary_token_and_finishes_with_a_code(anon_client, os_person):
    first = anon_client.post("/auth/os-login", json=os_credentials())
    setup = anon_client.post("/auth/totp/setup", headers=bearer(first))
    secret = parse_qs(urlparse(setup.json()["qr_uri"]).query)["secret"][0]

    step = anon_client.post("/auth/os-login", json=os_credentials())
    verified = anon_client.post("/auth/totp/verify", json={"temp_token": step.json()["temp_token"], "code": pyotp.TOTP(secret).now()})

    assert setup.status_code == 200
    assert step.status_code == 200 and step.json()["totp_required"] is True and "access_token" not in step.json()
    assert verified.status_code == 200
    assert verified.json()["user"]["user_id"] == os_person["user_id"] and verified.json()["access_token"]


def test_a_policy_that_covers_the_os_account_asks_it_to_enrol_before_any_token(client, anon_client, os_person):
    set_policy(client, tfa_scope="all", tfa_grace_days=0)

    response = anon_client.post("/auth/os-login", json=os_credentials())

    body = response.json()
    assert response.status_code == 200
    assert body == {"totp_setup_required": True, "temp_token": body["temp_token"]}


def test_a_host_that_cannot_decide_is_unavailable_and_never_counts_as_a_failure(client, anon_client, os_person, os_host):
    set_policy(client, lock_attempts=3)
    os_host.fail_with(3)

    broken = [anon_client.post("/auth/os-login", json=os_credentials(password=WRONG_PASSWORD)) for _ in range(4)]
    recovered = anon_client.post("/auth/os-login", json=os_credentials())

    assert [response.status_code for response in broken] == [503] * 4
    assert all(response.json() == {"detail": "os_login_unavailable"} for response in broken)
    assert recovered.status_code == 200


def test_os_login_is_unavailable_when_the_policy_turns_it_off(client, anon_client, os_person, os_host):
    set_policy(client, os_login_enabled=False)

    response = anon_client.post("/auth/os-login", json=os_credentials())

    assert response.status_code == 503
    assert response.json() == {"detail": "os_login_unavailable"}
    assert os_host.calls == []


def test_unavailable_os_login_never_locks_a_registered_account(client, anon_client, os_person):
    set_policy(client, os_login_enabled=False, lock_attempts=3)

    results = [anon_client.post("/auth/os-login", json=os_credentials(password=WRONG_PASSWORD)) for _ in range(4)]

    assert [result.status_code for result in results] == [503] * 4


def test_a_host_without_a_sign_in_backend_answers_unavailable(client, anon_client, no_os_host):
    response = anon_client.post("/auth/os-login", json=os_credentials())

    assert response.status_code == 503
    assert response.json() == {"detail": "os_login_unavailable"}
    assert anon_client.get("/auth/login-options").json() == {"os_login": False, "admin_setup_failed": False}


def test_login_options_offer_os_login_when_the_host_has_a_backend(anon_client, os_host):
    response = anon_client.get("/auth/login-options")

    assert response.status_code == 200
    assert response.json() == {"os_login": True, "admin_setup_failed": False}


@pytest.mark.parametrize("name", ["", "   ", "-option", "two words", "with/slash", "with:colon", "user@host", "x" * 101],
                         ids=["empty", "blank", "dash", "space", "slash", "colon", "at", "too-long"])
def test_os_login_with_an_unusable_account_name_is_refused_before_the_host_is_asked(anon_client, os_host, name):
    response = anon_client.post("/auth/os-login", json=os_credentials(username=name))

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}
    assert os_host.calls == []


@pytest.mark.parametrize("payload", [{"username": "someone"}, {"password": "x"}, {}], ids=["no-password", "no-username", "empty"])
def test_os_login_without_a_required_field_is_a_validation_error(anon_client, payload):
    response = anon_client.post("/auth/os-login", json=payload)

    assert response.status_code == 422


@pytest.mark.parametrize("name,expected", [("alice", "alice"), ("  alice  ", "alice"), ("a.b-c_d", "a.b-c_d")])
def test_os_account_names_are_trimmed_and_kept(name, expected):
    skip_on_windows()
    assert os_auth.normalize_username(name) == expected


@pytest.mark.parametrize("name", ["", "  ", "-x", "a b", "a/b", "a\\b", "a:b", "a@b", "a\tb", "x" * 101])
def test_unusable_os_account_names_are_rejected(name):
    skip_on_windows()
    with pytest.raises(ValueError):
        os_auth.normalize_username(name)
