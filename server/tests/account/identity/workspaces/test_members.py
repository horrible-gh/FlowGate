"""Workspace members: candidates, add, role change, removal and the owner hand-over."""
import pytest

from testkit import seed
from testkit.seed import account_identity as identity_seed

# (membership of the target, action) -> (response status, error code, direct role afterwards; "gone": not a member)
MEMBER_STATES = {
    ("none", "add"): (201, None, "member"),
    ("none", "change"): (404, "member_not_found", "gone"),
    ("none", "remove"): (404, "member_not_found", "gone"),
    ("member", "add"): (409, "already_member", "member"),
    ("member", "change"): (200, None, "admin"),
    ("member", "remove"): (200, None, "gone"),
    ("admin", "add"): (409, "already_member", "admin"),
    ("admin", "change"): (200, None, "member"),
    ("admin", "remove"): (200, None, "gone"),
    ("owner", "add"): (409, "already_member", "owner"),
    ("owner", "change"): (409, "owner_locked", "owner"),
    ("owner", "remove"): (409, "owner_locked", "owner"),
    ("team", "add"): (201, None, "member"),
    ("team", "change"): (409, "member_via_team", None),
    ("team", "remove"): (409, "member_via_team", None),
}
# (kind of workspace, who asks, response status): only the current Owner hands over; a system administrator only names
# an Owner for a workspace that has none.
TRANSFERS = [
    ("owned", "system-admin", 403), ("owned", "other-system-admin", 403), ("owned", "owner", 200),
    ("owned", "workspace-admin", 403), ("owned", "member", 403),
    ("ownerless", "system-admin", 200), ("ownerless", "other-system-admin", 200),
    ("ownerless", "workspace-admin", 403), ("ownerless", "member", 403),
    ("disabled", "system-admin", 403), ("disabled", "other-system-admin", 403), ("disabled", "owner", 200),
    ("disabled", "workspace-admin", 403), ("disabled", "member", 403),
]


def make_workspace(client, name="Side Space", **extra) -> dict:
    created = client.post("/api/v1/workspaces", json={"name": name, **extra})
    assert created.status_code == 201, created.text
    return created.json()


def member_row(detail, user) -> dict:
    return next(row for row in detail["members"] if row["user_id"] == user["user_id"])


def send(caller, method, path, body=None):
    """One access change: previewed first, then applied against the revision the preview reports."""
    preview = caller.request(method, path, params={"preview": "true"}, json=body)
    if preview.status_code >= 400:
        return preview
    return caller.request(method, path, params={"revision": preview.json()["revision"]}, json=body)


def test_member_candidates_are_active_people_not_yet_in_the_workspace(client, workspace_id, user, admin_user):
    everyone = client.get(f"/api/v1/workspaces/{workspace_id}/member-candidates").json()["users"]
    filtered = client.get(f"/api/v1/workspaces/{workspace_id}/member-candidates", params={"q": user["username"]}).json()["users"]

    assert user["user_id"] in {row["user_id"] for row in everyone}
    assert admin_user["user_id"] not in {row["user_id"] for row in everyone}
    assert [row["user_id"] for row in filtered] == [user["user_id"]]


def test_member_candidates_are_refused_to_a_plain_member(api_client, user, workspace_id, member):
    response = api_client(user).get(f"/api/v1/workspaces/{workspace_id}/member-candidates")

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_member_candidates_of_an_unknown_workspace_are_not_found(client):
    response = client.get("/api/v1/workspaces/no-such-workspace/member-candidates")

    assert response.status_code == 404


def test_a_member_is_added_with_the_previewed_revision(client, user, workspace_id, revision_of):
    body = {"user_id": user["user_id"], "role": "admin"}
    revision = revision_of(client, "POST", f"/api/v1/workspaces/{workspace_id}/members", body)

    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", params={"revision": revision}, json=body)

    assert response.status_code == 201
    assert response.json()["revision"] == revision + 1
    assert member_row(client.get(f"/api/v1/workspaces/{workspace_id}").json(), user)["role"] == "admin"


def test_adding_a_member_needs_the_revision(client, user, workspace_id):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", json={"user_id": user["user_id"]})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}


def test_a_revision_another_change_has_outdated_is_a_conflict_and_adds_nobody(client, user, workspace_id, revision_of, change):
    body = {"user_id": user["user_id"], "role": "member"}
    stale = revision_of(client, "POST", f"/api/v1/workspaces/{workspace_id}/members", body)
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"member": "review"})

    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", params={"revision": stale}, json=body)

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert user["user_id"] not in {row["user_id"] for row in client.get(f"/api/v1/workspaces/{workspace_id}").json()["members"]}


def test_adding_an_unknown_user_is_refused(client, workspace_id):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", params={"preview": "true"}, json={"user_id": "no-such-user"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}


def test_adding_a_disabled_user_is_refused(client, workspace_id):
    other = seed.users.create_user()
    client.patch(f"/api/v1/users/{other['user_id']}", json={"is_active": 0})

    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", params={"preview": "true"}, json={"user_id": other["user_id"]})

    assert response.status_code == 422 and response.json() == {"detail": {"code": "user_disabled"}}


@pytest.mark.parametrize("body", [{}, {"user_id": "x", "role": "owner"}], ids=["missing-user", "owner-role"])
def test_adding_a_member_with_an_invalid_body_is_a_validation_error(client, workspace_id, body):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/members", json=body)

    assert response.status_code == 422


def test_adding_a_member_is_refused_to_a_plain_member(api_client, user, workspace_id, member):
    response = api_client(user).post(f"/api/v1/workspaces/{workspace_id}/members", params={"preview": "true"}, json={"user_id": user["user_id"]})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


@pytest.mark.parametrize("state,action", list(MEMBER_STATES), ids=[f"{state}-{action}" for state, action in MEMBER_STATES])
def test_every_membership_state_and_action_gives_the_expected_answer_and_stored_membership(client, workspace_id, user, admin_user,
                                                                                             linked_team, change, state, action):
    members = f"/api/v1/workspaces/{workspace_id}/members"
    target = admin_user if state == "owner" else user
    if state in ("member", "admin"):
        change(client, "POST", members, {"user_id": user["user_id"], "role": state})
    elif state == "team":
        change(client, "PUT", f"/api/v1/teams/{linked_team['team_id']}/members/{user['user_id']}")
    one = f"{members}/{target['user_id']}"
    request = {"add": ("POST", members, {"user_id": target["user_id"], "role": "member"}),
               "change": ("PATCH", one, {"role": "member" if state == "admin" else "admin"}),
               "remove": ("DELETE", one, None)}[action]
    status, code, direct_role = MEMBER_STATES[(state, action)]

    response = send(client, *request)

    detail = client.get(f"/api/v1/workspaces/{workspace_id}").json()
    rows = {row["user_id"]: row for row in detail["members"]}
    assert response.status_code == status
    if code:
        assert response.json()["detail"]["code"] == code
    if direct_role == "gone":
        assert target["user_id"] not in rows
    else:
        assert rows[target["user_id"]]["direct_role"] == direct_role


def test_a_member_through_a_team_is_refused_with_the_teams_that_bring_them_in(client, linked_team, workspace_id, user, change):
    change(client, "PUT", f"/api/v1/teams/{linked_team['team_id']}/members/{user['user_id']}")

    changed = client.patch(f"/api/v1/workspaces/{workspace_id}/members/{user['user_id']}", params={"preview": "true"}, json={"role": "admin"})
    removed = client.delete(f"/api/v1/workspaces/{workspace_id}/members/{user['user_id']}", params={"preview": "true"})

    assert changed.status_code == removed.status_code == 409
    assert changed.json()["detail"]["code"] == removed.json()["detail"]["code"] == "member_via_team"
    assert [row["team_id"] for row in changed.json()["detail"]["teams"]] == [linked_team["team_id"]]


def test_a_removed_member_can_be_added_again(client, workspace_id, member, change):
    members = f"/api/v1/workspaces/{workspace_id}/members"
    change(client, "DELETE", f"{members}/{member['user_id']}")

    readded = change(client, "POST", members, {"user_id": member["user_id"], "role": "admin"})

    assert member_row(readded, member)["direct_role"] == "admin"


@pytest.mark.parametrize("body", [{}, {"role": "owner"}], ids=["missing-role", "owner-role"])
def test_changing_a_member_role_with_an_invalid_body_is_a_validation_error(client, workspace_id, member, body):
    response = client.patch(f"/api/v1/workspaces/{workspace_id}/members/{member['user_id']}", json=body)

    assert response.status_code == 422


def test_member_changes_are_refused_to_a_plain_member(api_client, user, workspace_id, member, admin_user):
    patch = api_client(user).patch(f"/api/v1/workspaces/{workspace_id}/members/{admin_user['user_id']}", params={"preview": "true"}, json={"role": "admin"})
    delete = api_client(user).delete(f"/api/v1/workspaces/{workspace_id}/members/{admin_user['user_id']}", params={"preview": "true"})

    assert (patch.status_code, delete.status_code) == (403, 403)
    assert patch.json() == delete.json() == {"detail": {"code": "forbidden"}}


def test_the_owner_hands_the_workspace_to_a_member_and_becomes_an_admin(client, workspace_id, member, admin_user, revision_of, api_client):
    body = {"user_id": member["user_id"]}
    revision = revision_of(client, "POST", f"/api/v1/workspaces/{workspace_id}/owner", body)

    response = client.post(f"/api/v1/workspaces/{workspace_id}/owner", params={"revision": revision}, json=body)

    assert response.status_code == 200
    assert response.json()["result"]["owner"]["user_id"] == member["user_id"]
    detail = client.get(f"/api/v1/workspaces/{workspace_id}").json()
    assert member_row(detail, member)["role"] == "owner" and member_row(detail, admin_user)["role"] == "admin"
    assert [row["role"] for row in detail["members"]].count("owner") == 1
    assert (detail["can_transfer_owner"], api_client(member).get(f"/api/v1/workspaces/{workspace_id}").json()["can_transfer_owner"]) == (False, True)


def test_the_previous_owner_cannot_hand_over_again(client, api_client, workspace_id, member, admin_user):
    assert send(client, "POST", f"/api/v1/workspaces/{workspace_id}/owner", {"user_id": member["user_id"]}).status_code == 200

    response = send(client, "POST", f"/api/v1/workspaces/{workspace_id}/owner", {"user_id": admin_user["user_id"]})

    detail = api_client(member).get(f"/api/v1/workspaces/{workspace_id}").json()
    assert response.status_code == 403 and response.json() == {"detail": {"code": "forbidden"}}
    assert detail["owner"]["user_id"] == member["user_id"]


def test_the_owner_hands_over_to_someone_who_is_in_only_through_a_team(client, linked_team, workspace_id, user, admin_user, change):
    change(client, "PUT", f"/api/v1/teams/{linked_team['team_id']}/members/{user['user_id']}")

    response = send(client, "POST", f"/api/v1/workspaces/{workspace_id}/owner", {"user_id": user["user_id"]})

    detail = client.get(f"/api/v1/workspaces/{workspace_id}").json()
    assert response.status_code == 200
    assert (member_row(detail, user)["role"], member_row(detail, user)["direct_role"]) == ("owner", "owner")
    assert {source["kind"] for source in member_row(detail, user)["sources"]} == {"direct", "team"}
    assert member_row(detail, admin_user)["role"] == "admin"


def test_the_owner_cannot_hand_over_to_themselves_or_to_a_stranger_or_a_disabled_user(client, workspace_id, member, admin_user):
    other = seed.users.create_user()
    client.patch(f"/api/v1/users/{member['user_id']}", json={"is_active": 0})

    already = client.post(f"/api/v1/workspaces/{workspace_id}/owner", params={"preview": "true"}, json={"user_id": admin_user["user_id"]})
    stranger = client.post(f"/api/v1/workspaces/{workspace_id}/owner", params={"preview": "true"}, json={"user_id": other["user_id"]})
    disabled = client.post(f"/api/v1/workspaces/{workspace_id}/owner", params={"preview": "true"}, json={"user_id": member["user_id"]})

    assert already.json() == {"detail": {"code": "already_owner"}} and already.status_code == 409
    assert stranger.json() == {"detail": {"code": "member_not_found"}} and stranger.status_code == 404
    assert disabled.json() == {"detail": {"code": "user_disabled"}} and disabled.status_code == 422


@pytest.mark.parametrize("kind,actor,status", TRANSFERS, ids=[f"{kind}-{actor}" for kind, actor, _ in TRANSFERS])
def test_only_the_current_owner_hands_over_and_a_system_admin_only_names_an_owner_for_an_ownerless_workspace(
        client, api_client, kind, actor, status):
    owner, workspace_admin, plain = seed.users.create_user(), seed.users.create_user(), seed.users.create_user()
    wid = make_workspace(client, owner_user_id=owner["user_id"])["workspace_id"]
    path = f"/api/v1/workspaces/{wid}"
    for person, role in ((workspace_admin, "admin"), (plain, "member")):
        assert send(client, "POST", f"{path}/members", {"user_id": person["user_id"], "role": role}).status_code == 201
    if kind == "ownerless":
        identity_seed.remove_workspace_member(wid, owner["user_id"])
    elif kind == "disabled":
        assert client.patch(path, json={"status": "disabled"}).status_code == 200
    caller = {"system-admin": client, "other-system-admin": api_client(seed.users.create_admin()), "owner": api_client(owner),
              "workspace-admin": api_client(workspace_admin), "member": api_client(plain)}[actor]

    flag = caller.get(path).json()["can_transfer_owner"]
    response = send(caller, "POST", f"{path}/owner", {"user_id": plain["user_id"]})

    detail = client.get(path).json()
    owners = [row["user_id"] for row in detail["members"] if row["role"] == "owner"]
    assert flag is (status == 200) and response.status_code == status
    if status == 200:
        assert owners == [plain["user_id"]] and detail["owner"]["user_id"] == plain["user_id"]
    else:
        assert response.json() == {"detail": {"code": "forbidden"}}
        assert (detail["owner"] or {}).get("user_id") == (None if kind == "ownerless" else owner["user_id"])


def test_handing_over_without_a_user_is_a_validation_error(client, workspace_id):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/owner", json={})

    assert response.status_code == 422


def test_handing_over_is_refused_to_someone_who_is_not_the_owner(api_client, user, workspace_id, member):
    response = api_client(user).post(f"/api/v1/workspaces/{workspace_id}/owner", params={"preview": "true"}, json={"user_id": user["user_id"]})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}
