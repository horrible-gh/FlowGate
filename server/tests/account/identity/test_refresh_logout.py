"""Token creation, refresh with rotation, reuse detection and idle expiry, and logout."""
import logging
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from flowgate.account.identity.auth import jwt_service

REFRESH_LOGGER = "flowgate.auth.refresh"
INVALID = {"detail": "Invalid authentication credentials"}
# Refresh paths: the steps one browser takes and the status of each. ``newest`` is the latest refresh token
# the browser holds, ``original`` the one from the sign-in (already rotated once the browser has refreshed).
REFRESH_PATHS = [
    pytest.param(["newest"], [200], id="refresh-once"),
    pytest.param(["newest", "newest"], [200, 200], id="refresh-twice-with-each-new-token"),
    pytest.param(["newest", "original"], [200, 401], id="the-rotated-token-is-refused"),
    pytest.param(["newest", "original", "newest"], [200, 401, 401], id="reuse-ends-the-newest-token-too"),
    pytest.param(["logout", "original"], [200, 401], id="no-refresh-after-logout"),
]


def sign_in(anon_client, user) -> dict:
    response = anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def refusal_log(caplog) -> str:
    """The single warning the refresh route left behind."""
    records = [record for record in caplog.records if record.name == REFRESH_LOGGER]
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    return records[0].getMessage()


def test_created_tokens_carry_their_kind_and_subject():
    access, access_jti = jwt_service.create_access_token("usr_001", "alice", ["role_admin"])
    refresh, refresh_jti, _expires = jwt_service.create_refresh_token("usr_001")
    temp, temp_jti = jwt_service.create_temp_token("usr_002")

    access_claims, refresh_claims, temp_claims = (jwt_service.decode_token(token) for token in (access, refresh, temp))

    assert (access_claims["sub"], access_claims["username"], access_claims["roles"]) == ("usr_001", "alice", ["role_admin"])
    assert (access_claims["type"], access_claims["jti"]) == ("access", access_jti)
    assert (refresh_claims["sub"], refresh_claims["type"], refresh_claims["jti"]) == ("usr_001", "refresh", refresh_jti)
    assert (temp_claims["sub"], temp_claims["type"], temp_claims["jti"]) == ("usr_002", "temp", temp_jti)
    assert temp_claims["totp_pending"] is True


def test_expired_and_malformed_tokens_are_told_apart():
    expired, _jti = jwt_service.create_access_token("usr_001", "alice", [], expires_delta=timedelta(seconds=-1))

    with pytest.raises(jwt.ExpiredSignatureError):
        jwt_service.decode_token(expired)
    with pytest.raises(jwt.InvalidTokenError):
        jwt_service.decode_token("not.a.valid.token")
    assert jwt_service.decode_token_no_verify_exp(expired)["sub"] == "usr_001"


def test_refresh_rotates_the_tokens(anon_client, user):
    tokens = sign_in(anon_client, user)

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    body = response.json()
    assert response.status_code == 200
    assert body["token_type"] == "bearer"
    assert body["refresh_token"] != tokens["refresh_token"]
    assert anon_client.get("/auth/me", headers=bearer(body["access_token"])).status_code == 200


@pytest.mark.parametrize("steps,statuses", REFRESH_PATHS)
def test_refresh_follows_the_rotation_table(anon_client, user, steps, statuses):
    tokens = sign_in(anon_client, user)
    original = newest = tokens["refresh_token"]
    results = []

    for step in steps:
        if step == "logout":
            response = anon_client.post("/auth/logout", json={}, headers=bearer(tokens["access_token"]))
        else:
            response = anon_client.post("/auth/refresh", json={"refresh_token": newest if step == "newest" else original})
            newest = response.json().get("refresh_token", newest)
        results.append(response.status_code)

    assert results == statuses


def test_reusing_a_rotated_refresh_token_revokes_every_session(anon_client, api_client, user):
    tokens = sign_in(anon_client, user)
    other_browser = api_client(user)
    renewed = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).json()

    reuse = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    after = anon_client.post("/auth/refresh", json={"refresh_token": renewed["refresh_token"]})

    assert reuse.status_code == 401
    assert reuse.json() == {"detail": "Token reuse detected. All sessions revoked."}
    assert after.status_code == 401
    assert other_browser.get("/auth/me").status_code == 401


@pytest.mark.parametrize("token", ["not-a-token", ""], ids=["garbage", "empty"])
def test_unreadable_refresh_token_is_refused(anon_client, token):
    response = anon_client.post("/auth/refresh", json={"refresh_token": token})

    assert response.status_code == 401
    assert response.json() == INVALID


def test_access_token_is_not_a_refresh_token(anon_client, user):
    tokens = sign_in(anon_client, user)

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})

    assert response.status_code == 401
    assert response.json() == INVALID


def test_signed_but_unknown_refresh_token_is_refused(anon_client, user):
    stranger, _jti, _expires = jwt_service.create_refresh_token(user["user_id"])

    response = anon_client.post("/auth/refresh", json={"refresh_token": stranger})

    assert response.status_code == 401
    assert response.json() == INVALID


def test_expired_refresh_token_is_refused(anon_client, user):
    stale, _jti, _expires = jwt_service.create_refresh_token(user["user_id"], datetime.now(timezone.utc) - timedelta(seconds=5))

    response = anon_client.post("/auth/refresh", json={"refresh_token": stale})

    assert response.status_code == 401
    assert response.json() == {"detail": "Token has expired"}


def test_expired_access_token_is_refused(anon_client, user):
    stale, _jti = jwt_service.create_access_token(user["user_id"], user["username"], [], expires_delta=timedelta(seconds=-1))

    response = anon_client.get("/auth/me", headers=bearer(stale))

    assert response.status_code == 401
    assert response.json() == {"detail": "Token has expired"}


def test_refresh_after_logout_reports_the_revoked_session(anon_client, user):
    tokens = sign_in(anon_client, user)
    assert anon_client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]},
                            headers=bearer(tokens["access_token"])).status_code == 200

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 401
    assert response.json() == {"detail": "session_revoked"}


def test_refresh_for_a_disabled_user_is_refused(client, anon_client, user):
    tokens = sign_in(anon_client, user)
    assert client.post(f"/api/v1/system/users/{user['user_id']}/disable").status_code == 200

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 401
    assert response.json() == {"detail": "session_revoked"}


def test_refresh_of_an_idle_session_signs_it_out(clock, anon_client, user):
    # The fake clock stamps the session months in the past, far beyond the default idle limit.
    tokens = sign_in(anon_client, user)

    idle = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    again = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert idle.status_code == 401 and idle.json() == {"detail": "session_idle"}
    assert again.status_code == 401 and again.json() == {"detail": "session_revoked"}


def test_refresh_without_a_token_is_a_validation_error(anon_client):
    response = anon_client.post("/auth/refresh", json={})

    assert response.status_code == 422


def test_refused_refresh_leaves_a_warning_without_the_token(caplog, anon_client):
    caplog.set_level(logging.WARNING, logger=REFRESH_LOGGER)

    response = anon_client.post("/auth/refresh", json={"refresh_token": "not-a-token"})

    text = refusal_log(caplog)
    assert response.status_code == 401 and response.json() == INVALID
    assert "reason=token_invalid" in text and "not-a-token" not in text


def test_reuse_is_logged_with_the_user_and_the_session(caplog, anon_client, user):
    tokens = sign_in(anon_client, user)
    session_id = anon_client.get("/auth/sessions", headers=bearer(tokens["access_token"])).json()["sessions"][0]["session_id"]
    assert anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 200
    caplog.set_level(logging.WARNING, logger=REFRESH_LOGGER)

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    text = refusal_log(caplog)
    assert response.status_code == 401
    assert "reason=reuse_detected" in text and f"user_id={user['user_id']}" in text and f"session_id={session_id}" in text
    assert tokens["refresh_token"] not in text


def test_idle_refresh_is_logged_as_session_idle(caplog, clock, anon_client, user):
    tokens = sign_in(anon_client, user)
    caplog.set_level(logging.WARNING, logger=REFRESH_LOGGER)

    response = anon_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 401
    assert "reason=session_idle" in refusal_log(caplog)


def test_logout_ends_the_session_and_the_access_token(anon_client, user):
    tokens = sign_in(anon_client, user)

    response = anon_client.post("/auth/logout", json={}, headers=bearer(tokens["access_token"]))
    after = anon_client.get("/auth/me", headers=bearer(tokens["access_token"]))

    assert response.status_code == 200
    assert response.json() == {"message": "Logged out successfully"}
    assert after.status_code == 401
    assert after.json() == {"detail": "Token has been revoked"}


def test_logout_ignores_a_refresh_token_it_cannot_read(anon_client, user):
    tokens = sign_in(anon_client, user)

    response = anon_client.post("/auth/logout", json={"refresh_token": "not-a-token"}, headers=bearer(tokens["access_token"]))

    assert response.status_code == 200
    assert anon_client.get("/auth/me", headers=bearer(tokens["access_token"])).status_code == 401


def test_logout_without_a_session_is_refused(anon_client):
    response = anon_client.post("/auth/logout", json={})

    assert response.status_code == 401


def test_logout_without_a_body_is_a_validation_error(user_client):
    response = user_client.post("/auth/logout")

    assert response.status_code == 422
