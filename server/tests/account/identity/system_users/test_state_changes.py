"""System > Users: administrator flag, disable / enable, invitations and resets, with their state transitions."""
import pytest

from testkit import seed

NEW = {"name": "New Person", "email": "new.person@example.test"}


def create(client, **changes) -> dict:
    response = client.post("/api/v1/system/users", json={**NEW, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def state_of(client, user_id: str) -> str:
    return client.get(f"/api/v1/system/users/{user_id}").json()["state"]


def test_the_administrator_flag_is_set_and_cleared(client, user):
    on = client.put(f"/api/v1/system/users/{user['user_id']}/admin", json={"is_admin": True})
    off = client.put(f"/api/v1/system/users/{user['user_id']}/admin", json={"is_admin": False})

    assert on.status_code == 200 and on.json()["is_admin"] is True
    assert off.status_code == 200 and off.json()["is_admin"] is False
    assert client.get(f"/api/v1/system/users/{user['user_id']}").json()["is_admin"] is False


def test_the_last_administrator_keeps_the_flag(client, admin_user):
    response = client.put(f"/api/v1/system/users/{admin_user['user_id']}/admin", json={"is_admin": False})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_admin"}}
    assert client.get(f"/api/v1/system/users/{admin_user['user_id']}").json()["is_admin"] is True


@pytest.mark.parametrize("body", [{}, {"is_admin": "maybe"}, {"is_admin": True, "extra": 1}], ids=["empty", "not-boolean", "extra-field"])
def test_the_administrator_flag_with_an_invalid_body_is_a_validation_error(client, user, body):
    response = client.put(f"/api/v1/system/users/{user['user_id']}/admin", json=body)

    assert response.status_code == 422


def test_the_administrator_flag_of_an_unknown_user_is_not_found(client):
    response = client.put("/api/v1/system/users/no-such-user/admin", json={"is_admin": True})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}


def test_disable_blocks_sign_in_and_enable_restores_it(client, anon_client, user):
    off = client.post(f"/api/v1/system/users/{user['user_id']}/disable")
    refused = anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    listed_off = state_of(client, user["user_id"])
    on = client.post(f"/api/v1/system/users/{user['user_id']}/enable")
    restored = anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})

    assert off.status_code == 200 and off.json()["state"] == "disabled"
    assert refused.status_code == 403 and listed_off == "disabled"
    assert on.status_code == 200 and on.json()["state"] == "active"
    assert restored.status_code == 200


def test_disable_ends_the_sessions_of_the_user(client, user_client, user):
    client.post(f"/api/v1/system/users/{user['user_id']}/disable")

    response = user_client.get("/auth/me")

    assert response.status_code == 401


def test_disable_refuses_the_last_administrator_and_oneself(client, admin_user):
    last = client.post(f"/api/v1/system/users/{admin_user['user_id']}/disable")
    seed.users.create_admin()
    itself = client.post(f"/api/v1/system/users/{admin_user['user_id']}/disable")

    assert last.status_code == 409 and last.json() == {"detail": {"code": "last_admin"}}
    assert itself.status_code == 409 and itself.json() == {"detail": {"code": "cannot_disable_self"}}
    assert state_of(client, admin_user["user_id"]) == "active"


def test_disable_refuses_a_workspace_owner_and_names_the_workspaces(client, user):
    owned = client.post("/api/v1/workspaces", json={"name": "Owned Space", "owner_user_id": user["user_id"]}).json()

    response = client.post(f"/api/v1/system/users/{user['user_id']}/disable")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "workspace_owner", "workspaces": [{"workspace_id": owned["workspace_id"], "name": "Owned Space"}]}}
    assert state_of(client, user["user_id"]) == "active"


def test_disable_refuses_the_last_project_administrator(client, project_admin, workspace_id, change):
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"owner": "none", "admin": "none"})

    response = client.post(f"/api/v1/system/users/{project_admin['user_id']}/disable")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_project_admin"}}
    assert state_of(client, project_admin["user_id"]) == "active"


def test_disable_and_enable_of_an_unknown_user_are_not_found(client):
    disable = client.post("/api/v1/system/users/no-such-user/disable")
    enable = client.post("/api/v1/system/users/no-such-user/enable")

    assert disable.status_code == enable.status_code == 404
    assert disable.json() == enable.json() == {"detail": {"code": "user_not_found"}}


def test_a_new_invitation_replaces_the_old_link(client, anon_client):
    first = create(client)
    old_token = first["invite_path"].split("invite=", 1)[1]

    response = client.post(f"/api/v1/system/users/{first['user']['user_id']}/invite")

    body = response.json()
    assert response.status_code == 200
    assert body["invite_path"] != first["invite_path"] and body["user"]["state"] == "invited"
    assert anon_client.get("/auth/invite", params={"token": old_token}).status_code == 404
    assert anon_client.get("/auth/invite", params={"token": body["invite_path"].split("invite=", 1)[1]}).status_code == 200


@pytest.mark.parametrize("steps,state,link_works", [
    ((), "invited", True),
    (("invite",), "invited", True),
    (("disable",), "disabled", False),
    (("disable", "enable"), "invited", False),
    (("disable", "enable", "invite"), "invited", True),
], ids=["created", "resent", "cancelled", "cancelled-then-enabled", "cancelled-enabled-resent"])
def test_invitation_state_transitions(client, anon_client, steps, state, link_works):
    created = create(client)
    uid, link = created["user"]["user_id"], created["invite_path"]
    for step in steps:
        response = client.post(f"/api/v1/system/users/{uid}/{step}")
        assert response.status_code == 200, response.text
        link = response.json().get("invite_path", link)

    opened = anon_client.get("/auth/invite", params={"token": link.split("invite=", 1)[1]})

    assert state_of(client, uid) == state
    assert opened.status_code == (200 if link_works else 404)


@pytest.mark.parametrize("disabled", [False, True], ids=["active", "disabled"])
def test_a_new_invitation_is_refused_for_someone_not_invited(client, user, disabled):
    if disabled:
        assert client.post(f"/api/v1/system/users/{user['user_id']}/disable").status_code == 200

    response = client.post(f"/api/v1/system/users/{user['user_id']}/invite")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "not_invited"}}


def test_a_new_invitation_is_refused_for_an_os_account(client):
    account = create(client, name="Os Person", auth_source="os", username="osperson", email=None)

    response = client.post(f"/api/v1/system/users/{account['user']['user_id']}/invite")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "os_user_no_password"}}


def test_a_new_invitation_for_an_unknown_user_is_not_found(client):
    response = client.post("/api/v1/system/users/no-such-user/invite")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}


def test_password_reset_returns_a_temporary_password_and_ends_the_sessions(client, user_client, anon_client, user):
    response = client.post(f"/api/v1/system/users/{user['user_id']}/password-reset")

    body = response.json()
    assert response.status_code == 200 and body["temp_password"]
    assert user_client.get("/auth/me").status_code == 401
    signed_in = anon_client.post("/auth/login", json={"username": user["username"], "password": body["temp_password"]})
    assert signed_in.json()["first_login_required"] is True


def test_password_reset_is_refused_for_an_os_account_and_an_unknown_user(client):
    account = create(client, name="Os Person", auth_source="os", username="osperson", email=None)

    os_account = client.post(f"/api/v1/system/users/{account['user']['user_id']}/password-reset")
    unknown = client.post("/api/v1/system/users/no-such-user/password-reset")

    assert os_account.status_code == 409 and os_account.json() == {"detail": {"code": "os_user_no_password"}}
    assert unknown.status_code == 404 and unknown.json() == {"detail": {"code": "user_not_found"}}


def test_two_factor_reset_removes_the_registration_and_the_backup_codes(client, user_client, user):
    user_client.post("/auth/totp/setup")
    assert client.get(f"/api/v1/system/users/{user['user_id']}").json()["tfa_enabled"] is True
    assert user_client.get("/api/v1/me/backup-codes").json()["total"] == 10

    response = client.post(f"/api/v1/system/users/{user['user_id']}/tfa-reset")

    assert response.status_code == 200
    assert response.json()["tfa_enabled"] is False
    assert user_client.get("/api/v1/me/backup-codes").json()["total"] == 0


def test_two_factor_reset_of_an_unknown_user_is_not_found(client):
    response = client.post("/api/v1/system/users/no-such-user/tfa-reset")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}
