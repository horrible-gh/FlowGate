import pytest

from flowgate.account.identity.users import admin as user_admin
from testkit import seed

STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}


@pytest.mark.parametrize("params, detail, challenge", [
    ({}, "Not authenticated", "Bearer"),
    ({"token": "not-a-jwt"}, "Token is invalid", None),
], ids=["token-missing", "token-unreadable"])
def test_stream_without_a_usable_token_is_refused_with_the_reason(api_client, params, detail, challenge):
    response = api_client().get("/api/v1/events/stream", params=params)
    assert response.status_code == 401
    assert response.json() == {"detail": detail}
    assert response.headers.get("www-authenticate") == challenge


def test_stream_after_logout_is_refused_as_revoked(api_client, store):
    client = api_client(seed.users.create_user())
    token = client.token
    assert client.post("/auth/logout", json={}).status_code == 200
    response = api_client().get("/api/v1/events/stream", params={"token": token})
    assert response.status_code == 401
    assert response.json() == {"detail": "Token has been revoked"}


def test_stream_for_a_deactivated_user_is_refused_with_the_reason(api_client, store):
    user = seed.users.create_user()
    client = api_client(user)
    user_admin.deactivate_user(user["user_id"])
    response = client.get("/api/v1/events/stream")
    assert response.status_code == 401
    assert response.json() == {"detail": "User account is inactive"}


def test_stream_opens_for_a_signed_in_user(api_client, store, stopped_server):
    client = api_client(seed.users.create_user())
    response = client.get("/api/v1/events/stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    for name, value in STREAM_HEADERS.items():
        assert response.headers[name] == value
    assert response.text == ""


def test_token_and_project_in_the_query_open_the_stream(api_client, store, stopped_server):
    admin = seed.users.create_admin()
    project = seed.projects.create_project(admin)
    token = api_client(admin).token
    response = api_client().get("/api/v1/events/stream", params={"token": token, "project": project["project_id"]})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")


def test_stream_for_an_unknown_project_is_not_found(api_client, store, stopped_server):
    client = api_client(seed.users.create_user())
    response = client.get("/api/v1/events/stream", params={"project": "no-such-project"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_stream_for_a_project_the_user_cannot_read_is_forbidden(api_client, store, stopped_server):
    project = seed.projects.create_project(seed.users.create_admin())
    outsider = api_client(seed.users.create_user())
    response = outsider.get("/api/v1/events/stream", params={"project": project["project_id"]})
    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_stream_while_the_login_cannot_be_checked_is_unavailable_and_asks_for_a_retry(
        api_client, store, stopped_server, auth_lookup):
    client = api_client(seed.users.create_user())
    auth_lookup.fail()
    response = client.get("/api/v1/events/stream")
    assert response.status_code == 503
    assert response.json() == {"ok": False, "error_message": "Authentication service temporarily unavailable"}
    assert response.headers["retry-after"] == "1"


def test_stream_is_available_again_once_the_login_can_be_checked(api_client, store, stopped_server, auth_lookup):
    client = api_client(seed.users.create_user())
    auth_lookup.fail()
    assert client.get("/api/v1/events/stream").status_code == 503
    auth_lookup.restore()
    response = client.get("/api/v1/events/stream")
    assert response.status_code == 200
