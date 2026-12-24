"""Sessions of the signed-in user: listing, ending them, idle expiry, the connection check and the caller's own profile."""
from datetime import datetime, timedelta, timezone

import pytest

from flowgate.account.identity.auth import jwt_service, session_store, token_store
from testkit import seed

NEW_PASSWORD = "Brand-New-Passw0rd!"
# Ways another browser's session ends: (action, status of the action, whether the caller's own session
# survives, what the other browser's old access token is told).
REVOKING_ACTIONS = [
    ("delete", 200, True, "session_revoked"),
    ("revoke-others", 200, True, "session_revoked"),
    ("password-change", 200, True, "session_revoked"),
    ("logout", 200, True, "Token has been revoked"),
    ("reuse-detected", 401, False, "session_revoked"),
    ("admin-disable", 200, False, "session_revoked"),
]


def sign_in(api_client, user):
    """A second browser: a new client with its own session."""
    other = api_client()
    other.login(user)
    return other


def session_ids(client) -> list[str]:
    return [row["session_id"] for row in client.get("/auth/sessions").json()["sessions"]]


def current_session_id(client) -> str:
    return next(row["session_id"] for row in client.get("/auth/sessions").json()["sessions"] if row["is_current"])


@pytest.fixture
def no_session_client(api_client, user):
    """A client whose access token carries no session id (an older token)."""
    token, _jti = jwt_service.create_access_token(user["user_id"], user["username"], [], False)
    return api_client(token=token)


def test_sessions_list_every_active_sign_in_and_mark_the_current_one(user_client, api_client, user):
    sign_in(api_client, user)

    response = user_client.get("/auth/sessions")

    rows = response.json()["sessions"]
    assert response.status_code == 200
    assert len(rows) == 2
    assert [row["is_current"] for row in rows].count(True) == 1
    assert {"session_id", "created_at", "last_used_at"} <= set(rows[0])


def test_sessions_without_a_token_are_refused(anon_client):
    response = anon_client.get("/auth/sessions")

    assert response.status_code == 401


def test_deleting_another_session_signs_that_browser_out(user_client, api_client, user):
    other_client = sign_in(api_client, user)
    other_id = current_session_id(other_client)

    response = user_client.delete(f"/auth/sessions/{other_id}")
    again = user_client.delete(f"/auth/sessions/{other_id}")

    assert response.status_code == 200
    assert response.json() == {"message": "Session revoked", "session_id": other_id}
    assert other_client.get("/auth/me").status_code == 401
    assert user_client.get("/auth/me").status_code == 200
    assert session_ids(user_client) == [current_session_id(user_client)]
    assert again.status_code == 404 and again.json() == {"detail": "session_not_found"}


def test_the_current_session_cannot_be_deleted_through_this_route(user_client):
    current = current_session_id(user_client)

    response = user_client.delete(f"/auth/sessions/{current}")

    assert response.status_code == 409
    assert response.json() == {"detail": "current_session_use_logout"}
    assert user_client.get("/auth/me").status_code == 200


def test_deleting_an_unknown_session_is_not_found(user_client):
    response = user_client.delete("/auth/sessions/no-such-session")

    assert response.status_code == 404
    assert response.json() == {"detail": "session_not_found"}


def test_a_session_of_another_user_cannot_be_deleted(user_client, api_client):
    stranger = seed.users.create_user()
    stranger_client = api_client(stranger)
    stranger_id = session_ids(stranger_client)[0]

    response = user_client.delete(f"/auth/sessions/{stranger_id}")

    assert response.status_code == 404
    assert stranger_client.get("/auth/me").status_code == 200


def test_deleting_a_session_without_a_token_is_refused(anon_client):
    response = anon_client.delete("/auth/sessions/any")

    assert response.status_code == 401


def test_revoke_others_keeps_only_the_current_session(user_client, api_client, user):
    other_client = sign_in(api_client, user)
    third_client = sign_in(api_client, user)

    response = user_client.post("/auth/sessions/revoke-others")

    assert response.status_code == 200
    assert response.json() == {"message": "Other sessions revoked", "revoked_count": 2}
    assert other_client.get("/auth/me").status_code == 401 and third_client.get("/auth/me").status_code == 401
    assert user_client.get("/auth/me").status_code == 200


def test_revoke_others_without_another_session_revokes_nothing(user_client):
    response = user_client.post("/auth/sessions/revoke-others")

    assert response.status_code == 200
    assert response.json() == {"message": "Other sessions revoked", "revoked_count": 0}


def test_revoke_others_needs_a_token_with_a_session(no_session_client):
    response = no_session_client.post("/auth/sessions/revoke-others")

    assert response.status_code == 409
    assert response.json() == {"detail": "current_session_unknown"}


def test_revoking_the_others_of_an_unknown_session_ends_only_refresh_tokens_without_a_session(api_client, user):
    first, second = api_client(), api_client()
    signed_in = [(client, client.login(user)["refresh_token"]) for client in (first, second)]
    token_store.store_refresh_token("no-session", user["user_id"], datetime.now(timezone.utc) + timedelta(days=1))

    count = session_store.revoke_other_sessions(user["user_id"], None, "revoke_others")

    assert count == 0
    assert len(session_ids(first)) == 2
    assert token_store.get_refresh_token("no-session")["revoked_at"] is not None
    for client, refresh_token in signed_in:
        assert client.get("/auth/me").status_code == 200
        assert client.post("/auth/refresh", json={"refresh_token": refresh_token}).status_code == 200


def test_revoke_others_without_a_token_is_refused(anon_client):
    response = anon_client.post("/auth/sessions/revoke-others")

    assert response.status_code == 401


@pytest.mark.parametrize("action,status,caller_survives,told", REVOKING_ACTIONS)
def test_an_active_session_ends_through_each_revoking_action(client, user_client, api_client, user, action, status, caller_survives, told):
    other_client = api_client()
    tokens = other_client.login(user)
    other_id = current_session_id(other_client)
    uid = user["user_id"]

    if action == "delete":
        response = user_client.delete(f"/auth/sessions/{other_id}")
    elif action == "revoke-others":
        response = user_client.post("/auth/sessions/revoke-others")
    elif action == "password-change":
        response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": NEW_PASSWORD})
    elif action == "logout":
        response = other_client.post("/auth/logout", json={})
    elif action == "reuse-detected":
        assert other_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 200
        response = other_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    else:
        response = client.post(f"/api/v1/system/users/{uid}/disable")

    other_after = other_client.get("/auth/me")
    refresh_after = other_client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == status
    assert other_after.status_code == 401 and other_after.json() == {"detail": told}
    assert refresh_after.status_code == 401
    assert (user_client.get("/auth/me").status_code == 200) is caller_survives


def test_a_session_idle_longer_than_the_policy_is_signed_out(clock, api_client, user):
    # The fake clock stamps the session months in the past, far beyond the default idle limit.
    idle_client = api_client(user)

    first = idle_client.get("/auth/me")
    second = idle_client.get("/auth/me")

    assert first.status_code == 401 and first.json() == {"detail": "session_idle"}
    assert second.status_code == 401 and second.json() == {"detail": "session_revoked"}


def test_connection_check_answers_ok_and_is_not_cached(user_client):
    response = user_client.get("/auth/connection-check")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert response.headers["Cache-Control"] == "no-store"


def test_connection_check_without_a_token_is_refused(anon_client):
    response = anon_client.get("/auth/connection-check")

    assert response.status_code == 401


def test_connection_check_reports_a_database_outage_instead_of_recovery(user_client, database_ping_fails):
    response = user_client.get("/auth/connection-check")

    assert response.status_code == 503
    assert "temporarily unavailable" in response.text
    assert response.headers["Retry-After"] == "1"


def test_me_describes_the_caller(user_client, user):
    response = user_client.get("/auth/me")

    body = response.json()
    assert response.status_code == 200
    assert body["user_id"] == user["user_id"] and body["username"] == user["username"]
    assert body["is_admin"] is False and body["first_login_required"] is False
    assert body["auth_source"] == "local"
    assert "capabilities" in body and "projects" in body


def test_me_lists_every_project_for_an_administrator(client, project):
    response = client.get("/auth/me")

    body = response.json()
    assert response.status_code == 200
    assert body["is_admin"] is True
    assert project["project_id"] in [row["project_id"] for row in body["projects"]]
    assert {row["role"] for row in body["projects"]} == {"role_admin"}


@pytest.mark.parametrize("token", ["", "not-a-token"], ids=["missing", "garbage"])
def test_me_without_a_usable_token_is_refused(api_client, token):
    caller = api_client(token=token)

    response = caller.get("/auth/me")

    assert response.status_code == 401
