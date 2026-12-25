"""Changing a user (PATCH), deactivating one (DELETE) and the active / disabled state transitions."""
from datetime import datetime, timezone

import pytest

from flowgate.account.identity.auth import token_store
from flowgate.account.identity.repository import users
from testkit import db, seed
from testkit.fakes import infra_db

LATER = datetime(2099, 1, 1, tzinfo=timezone.utc)


def refreshed_tokens(user_id: str) -> list[str]:
    """The ids of a sign-in's refresh token and of the two that replaced it, one after the other."""
    chain = [f"{user_id}-{number}" for number in range(3)]
    token_store.store_refresh_token(chain[0], user_id, LATER)
    for old, new in zip(chain, chain[1:]):
        token_store.rotate_refresh_token(old, new, user_id, LATER)
    return chain


def test_mysql_deletes_a_user_whose_token_was_refreshed_with_the_tokens(store, user):
    other = seed.users.create_user()
    gone, kept = refreshed_tokens(user["user_id"]), refreshed_tokens(other["user_id"])

    with infra_db.mysql_rules(store) as sent:
        users.delete(user["user_id"])

    assert [text.split()[0] for text in sent] == ["UPDATE", "DELETE"]
    assert users.get_by_id(user["user_id"]) is None
    assert [token_store.get_refresh_token(jti) for jti in gone] == [None, None, None]
    assert users.get_by_id(other["user_id"]) is not None
    assert [token_store.get_refresh_token(jti)["replaced_by"] for jti in kept] == [kept[1], kept[2], None]


def test_deleting_a_user_leaves_the_tokens_to_the_foreign_keys_of_the_database(store, user):
    """SQLite checks no foreign key outside a transaction, so there the tokens stay exactly as they were."""
    tokens = refreshed_tokens(user["user_id"])
    before = [token_store.get_refresh_token(jti) for jti in tokens]

    users.delete(user["user_id"])

    assert users.get_by_id(user["user_id"]) is None
    assert [token_store.get_refresh_token(jti) for jti in tokens] == (
        before if db.db_kind() == "sqlite" else [None, None, None])


def apply(client, step: str, user_id: str):
    """One state change on a user, through the route a screen or script would use."""
    if step == "patch_off":
        return client.patch(f"/api/v1/users/{user_id}", json={"is_active": 0})
    if step == "patch_on":
        return client.patch(f"/api/v1/users/{user_id}", json={"is_active": 1})
    if step == "delete":
        return client.delete(f"/api/v1/users/{user_id}")
    if step == "system_disable":
        return client.post(f"/api/v1/system/users/{user_id}/disable")
    return client.post(f"/api/v1/system/users/{user_id}/enable")


def state_of(client, user_id: str) -> str:
    return client.get(f"/api/v1/system/users/{user_id}").json()["state"]


def test_patch_changes_the_email_and_the_role(client, user):
    renamed = client.patch(f"/api/v1/users/{user['user_id']}", json={"email": "moved@example.test"})
    promoted = client.patch(f"/api/v1/users/{user['user_id']}", json={"role_id": "role_admin"})

    assert renamed.status_code == 200 and renamed.json()["email"] == "moved@example.test"
    assert promoted.status_code == 200 and promoted.json()["is_admin"] == 1
    stored = client.get(f"/rbac/users/{user['user_id']}/roles").json()
    assert ("__SYSTEM__", "role_admin") in {(row["project_id"], row["role_id"]) for row in stored}


def test_rename_to_a_taken_username_is_a_conflict_and_changes_nothing(client, user):
    other = seed.users.create_user()

    response = client.patch(f"/api/v1/users/{user['user_id']}",
                            json={"username": other["username"], "email": "moved@example.test"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "username_already_exists"}}
    stored = client.get(f"/api/v1/users/{user['user_id']}").json()
    assert (stored["username"], stored["email"]) == (user["username"], user["email"])


@pytest.mark.parametrize("fields", [{}, {"username": "renamed.person"}, {"is_active": 0}, {"role_id": "role_admin"}],
                         ids=["alone", "new-name", "disable", "role"])
def test_a_change_to_a_taken_address_is_a_conflict_and_changes_nothing(client, user, fields):
    other = seed.users.create_user()
    before = client.get(f"/api/v1/users/{user['user_id']}").json()

    response = client.patch(f"/api/v1/users/{user['user_id']}", json={"email": other["email"], **fields})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "email_already_exists"}}
    assert client.get(f"/api/v1/users/{user['user_id']}").json() == before


def test_a_change_to_a_taken_username_and_a_taken_address_names_the_username(client, user):
    other = seed.users.create_user()

    response = client.patch(f"/api/v1/users/{user['user_id']}",
                            json={"username": other["username"], "email": other["email"]})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "username_already_exists"}}


def test_the_own_address_can_be_sent_again(client, user):
    response = client.patch(f"/api/v1/users/{user['user_id']}",
                            json={"username": user["username"], "email": user["email"]})

    assert response.status_code == 200 and response.json()["email"] == user["email"]


def test_patch_with_an_unknown_activity_value_is_refused(client, user):
    response = client.patch(f"/api/v1/users/{user['user_id']}", json={"is_active": 2})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "status_invalid"}}
    assert state_of(client, user["user_id"]) == "active"


def test_patch_with_an_unknown_role_is_a_validation_error(client, user):
    response = client.patch(f"/api/v1/users/{user['user_id']}", json={"role_id": "role_owner"})

    assert response.status_code == 422


def test_patch_of_a_missing_user_is_not_found(client):
    response = client.patch("/api/v1/users/no-such-user", json={"email": "x@example.test"})

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


def test_patch_is_refused_for_a_member_without_system_rights(user_client, admin_user):
    response = user_client.patch(f"/api/v1/users/{admin_user['user_id']}", json={"email": "x@example.test"})

    assert response.status_code == 403


def test_the_last_administrator_keeps_the_administrator_role(client, admin_user):
    response = client.patch(f"/api/v1/users/{admin_user['user_id']}", json={"role_id": "role_viewer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_admin"}}
    assert client.get(f"/api/v1/users/{admin_user['user_id']}").json()["is_admin"] == 1


def test_an_os_account_cannot_be_renamed(client):
    created = client.post("/api/v1/system/users", json={"name": "Os Account", "auth_source": "os", "username": "osaccount"})
    assert created.status_code == 201, created.text
    uid = created.json()["user"]["user_id"]

    response = client.patch(f"/api/v1/users/{uid}", json={"username": "renamed"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "os_username_immutable"}}
    assert client.get(f"/api/v1/users/{uid}").json()["username"] == "osaccount"


def test_delete_deactivates_the_user_and_keeps_the_row(client, anon_client, user):
    response = client.delete(f"/api/v1/users/{user['user_id']}")

    body = response.json()
    assert response.status_code == 200
    assert body["detail"] == "deactivated" and body["user"]["is_active"] == 0
    assert client.get(f"/api/v1/users/{user['user_id']}").json()["username"] == user["username"]
    assert anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]}).status_code == 403


def test_delete_of_a_missing_user_is_not_found(client):
    response = client.delete("/api/v1/users/no-such-user")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}


def test_delete_is_refused_for_a_member_without_system_rights(client, user_client, admin_user):
    response = user_client.delete(f"/api/v1/users/{admin_user['user_id']}")

    assert response.status_code == 403
    assert client.get(f"/api/v1/users/{admin_user['user_id']}").json()["is_active"] == 1


@pytest.mark.parametrize("steps,state", [
    (("patch_off",), "disabled"),
    (("delete",), "disabled"),
    (("system_disable",), "disabled"),
    (("patch_off", "patch_on"), "active"),
    (("system_disable", "system_enable"), "active"),
    (("delete", "patch_on"), "active"),
    (("delete", "system_enable"), "active"),
    (("delete", "delete"), "disabled"),
    (("patch_off", "system_disable"), "disabled"),
    (("patch_on",), "active"),
    (("system_enable",), "active"),
], ids=lambda value: "-".join(value) if isinstance(value, tuple) else value)
def test_user_state_transitions(client, anon_client, user, steps, state):
    for step in steps:
        response = apply(client, step, user["user_id"])
        assert response.status_code == 200, response.text

    signed_in = anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    assert state_of(client, user["user_id"]) == state
    assert signed_in.status_code == (200 if state == "active" else 403)


@pytest.mark.parametrize("route", ["patch_off", "delete", "system_disable"])
@pytest.mark.parametrize("guard,code", [("last_admin", "last_admin"), ("self", "cannot_disable_self"),
                                        ("workspace_owner", "workspace_owner")])
def test_a_refused_disable_leaves_the_user_active(client, admin_user, guard, code, route):
    target = admin_user
    if guard == "self":
        seed.users.create_admin()
    if guard == "workspace_owner":
        target = seed.users.create_user()
        owned = client.post("/api/v1/workspaces", json={"name": "Owned Space", "owner_user_id": target["user_id"]})
        assert owned.status_code == 201, owned.text

    response = apply(client, route, target["user_id"])

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert state_of(client, target["user_id"]) == "active"


def test_disable_and_enable_keep_the_workspace_membership(client, member):
    def roles():
        return [row["role"] for row in client.get(f"/api/v1/system/users/{member['user_id']}").json()["workspaces"]]

    before = roles()
    assert apply(client, "system_disable", member["user_id"]).status_code == 200
    disabled = roles()
    assert apply(client, "system_enable", member["user_id"]).status_code == 200

    assert before == disabled == roles() == ["member"]
