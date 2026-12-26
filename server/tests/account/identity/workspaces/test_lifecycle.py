"""Workspaces: listing, create, detail, rename, disable, restore and delete."""
import pytest

from flowgate.account.identity.repository import workspaces as workspace_rows
from testkit import seed

STATUS_TRANSITIONS = [
    # (stored status, PATCH body, response status, stored status afterwards)
    ("active", {"status": "disabled"}, 200, "disabled"),
    ("active", {"status": "active"}, 200, "active"),
    ("active", {"name": "Renamed"}, 200, "active"),
    ("active", {"status": "paused"}, 422, "active"),
    ("disabled", {"status": "active"}, 200, "active"),
    ("disabled", {"status": "disabled"}, 200, "disabled"),
    ("disabled", {"name": "Renamed"}, 200, "disabled"),
    ("disabled", {"status": "paused"}, 422, "disabled"),
]

# action -> (method, path after the workspace, body, success status, applied against a previewed revision)
OWNER_ACTIONS = {
    "rename": ("PATCH", "", {"name": "Owner Renamed"}, 200, False),
    "enable": ("PATCH", "", {"status": "active"}, 200, False),
    "add-member": ("POST", "/members", {"user_id": "$other", "role": "member"}, 201, True),
    "change-defaults": ("PUT", "/access/defaults", {"member": "review"}, 200, True),
    "set-policy": ("PUT", "/policy", {"ai_mode": "allow"}, 200, False),
    "list-candidates": ("GET", "/member-candidates", None, 200, False),
    "transfer-owner": ("POST", "/owner", {"user_id": "$member"}, 200, True),
}
# What a disabled workspace takes away from its owner (viewing, renaming, enabling and handing over remain).
REFUSED_WHILE_DISABLED = {"add-member", "change-defaults", "set-policy", "list-candidates"}


def make_workspace(client, name="Side Space", **extra) -> dict:
    created = client.post("/api/v1/workspaces", json={"name": name, **extra})
    assert created.status_code == 201, created.text
    return created.json()


def member_row(detail, user) -> dict:
    return next(row for row in detail["members"] if row["user_id"] == user["user_id"])


def send(caller, method, path, body, revised):
    """One request; an access change is first previewed and then applied against the revision the preview reports."""
    if not revised:
        return caller.request(method, path, json=body)
    preview = caller.request(method, path, params={"preview": "true"}, json=body)
    if preview.status_code >= 400:
        return preview
    return caller.request(method, path, params={"revision": preview.json()["revision"]}, json=body)


def took_effect(action, detail, ids) -> bool:
    members = {row["user_id"] for row in detail["members"]}
    return {
        "rename": detail["name"] == "Owner Renamed",
        "enable": detail["status"] == "active",
        "add-member": ids["$other"] in members,
        "change-defaults": detail["access"]["defaults"]["member"] == "review",
        "set-policy": detail["policy"]["ai_mode"] == "allow",
        "list-candidates": True,
        "transfer-owner": detail["owner"]["user_id"] == ids["$member"],
    }[action]


def test_listing_shows_the_default_workspace_and_whether_the_caller_may_create(client, user_client, workspace_id):
    admin = client.get("/api/v1/workspaces").json()
    member = user_client.get("/api/v1/workspaces").json()

    default = next(row for row in admin["workspaces"] if row["workspace_id"] == workspace_id)
    assert default["is_default"] is True and default["my_role"] == "owner"
    assert admin["can_create"] is True
    assert member["can_create"] is False and workspace_id not in {row["workspace_id"] for row in member["workspaces"]}


def test_listing_counts_follow_members_and_projects_and_hide_workspaces_from_outsiders(client, api_client, admin_user, user, workspace_id, change):
    def default_row(caller):
        rows = caller.get("/api/v1/workspaces").json()["workspaces"]
        return next((row for row in rows if row["workspace_id"] == workspace_id), None)

    before = default_row(client)
    seed.projects.create_project(admin_user)
    change(client, "POST", f"/api/v1/workspaces/{workspace_id}/members", {"user_id": user["user_id"], "role": "member"})
    after = default_row(client)

    assert after["member_count"] == before["member_count"] + 1 and after["project_count"] == before["project_count"] + 1
    assert after["delete_blockers"]["members"] == before["delete_blockers"]["members"] + 1
    assert after["owner"]["user_id"] == admin_user["user_id"] and after["ai_policy_mode"] == "off"
    assert default_row(api_client(user))["my_role"] == "member"
    assert default_row(api_client(seed.users.create_user())) is None


def test_projects_without_a_workspace_are_listed_only_when_asked_for(admin_user, workspace_id):
    placed, unassigned = (seed.projects.create_project(admin_user)["project_id"] for _ in range(2))
    workspace_rows.set_project_workspace(unassigned, None)

    def listed(workspace, **options):
        return {row["project_id"] for row in workspace_rows.list_projects(workspace, **options)}

    assert listed(None) == set()
    assert listed(None, include_unassigned=True) == {unassigned}
    assert listed(workspace_id) == {placed}
    assert listed(workspace_id, include_unassigned=True) == {placed, unassigned}


def test_listing_without_a_session_is_refused(anon_client):
    response = anon_client.get("/api/v1/workspaces")

    assert response.status_code == 401


def test_create_makes_the_caller_the_owner(client, admin_user):
    response = client.post("/api/v1/workspaces", json={"name": "  Side   Space "})

    body = response.json()
    assert response.status_code == 201
    assert body["name"] == "Side Space" and body["status"] == "active" and body["is_default"] is False
    assert body["owner"]["user_id"] == admin_user["user_id"]
    assert body["policy"]["project_create"] == "owner_admin"


def test_create_can_name_another_owner(client, user):
    body = make_workspace(client, owner_user_id=user["user_id"])

    assert body["owner"]["user_id"] == user["user_id"]


def test_create_with_a_taken_name_is_a_conflict(client):
    make_workspace(client, "Taken Name")

    response = client.post("/api/v1/workspaces", json={"name": "taken   NAME"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "duplicate_name"}}


@pytest.mark.parametrize("body,code", [({"name": "   "}, "name_required"), ({"name": "n" * 101}, "name_too_long"),
                                       ({"name": "Fine", "owner_user_id": "no-such-user"}, "owner_invalid")])
def test_create_with_an_unusable_name_or_owner_is_refused(client, body, code):
    response = client.post("/api/v1/workspaces", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": code}}


@pytest.mark.parametrize("body", [{}, {"name": "Fine", "extra": 1}], ids=["missing-name", "extra-field"])
def test_create_with_an_invalid_body_is_a_validation_error(client, body):
    response = client.post("/api/v1/workspaces", json=body)

    assert response.status_code == 422


def test_create_is_for_system_administrators_only(user_client):
    response = user_client.post("/api/v1/workspaces", json={"name": "Sneaky"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_detail_lists_members_access_and_policy(client, workspace_id, member):
    response = client.get(f"/api/v1/workspaces/{workspace_id}")

    body = response.json()
    assert response.status_code == 200
    assert member_row(body, member)["role"] == "member"
    assert body["access"]["defaults"] == {"owner": "admin", "admin": "dev", "member": "none"}
    assert body["policy"]["ai_mode"] == "all" and body["policy"]["allowlist"] == []


def test_detail_of_an_unknown_workspace_is_not_found(client):
    response = client.get("/api/v1/workspaces/no-such-workspace")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "workspace_not_found"}}


def test_detail_is_refused_to_someone_outside_the_workspace(user_client, workspace_id):
    response = user_client.get(f"/api/v1/workspaces/{workspace_id}")

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


@pytest.mark.parametrize("stored,body,status,after", STATUS_TRANSITIONS,
                         ids=["active-disable", "active-enable", "active-rename", "active-invalid", "disabled-restore", "disabled-disable",
                              "disabled-rename", "disabled-invalid"])
def test_every_status_transition_is_applied_or_refused_and_the_stored_state_follows(client, stored, body, status, after):
    created = make_workspace(client)
    path = f"/api/v1/workspaces/{created['workspace_id']}"
    if stored == "disabled":
        assert client.patch(path, json={"status": "disabled"}).status_code == 200

    response = client.patch(path, json=body)

    detail = client.get(path).json()
    assert response.status_code == status
    expected_name = body["name"] if status == 200 and "name" in body else created["name"]
    assert detail["status"] == after and detail["name"] == expected_name


def test_rename_to_a_name_in_use_is_a_conflict(client):
    make_workspace(client, "First")
    second = make_workspace(client, "Second")

    response = client.patch(f"/api/v1/workspaces/{second['workspace_id']}", json={"name": "first"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "duplicate_name"}}


def test_the_default_workspace_cannot_be_disabled(client, workspace_id):
    response = client.patch(f"/api/v1/workspaces/{workspace_id}", json={"status": "disabled"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "default_workspace_locked"}}
    assert client.get(f"/api/v1/workspaces/{workspace_id}").json()["status"] == "active"


@pytest.mark.parametrize("body", [{"status": "paused"}, {"name": "x", "extra": 1}], ids=["unknown-status", "extra-field"])
def test_patch_with_an_invalid_body_is_a_validation_error(client, workspace_id, body):
    response = client.patch(f"/api/v1/workspaces/{workspace_id}", json=body)

    assert response.status_code == 422


def test_patch_of_an_unknown_workspace_is_not_found(client):
    response = client.patch("/api/v1/workspaces/no-such-workspace", json={"name": "x"})

    assert response.status_code == 404


def test_patch_is_refused_to_a_plain_member(api_client, client, user, workspace_id, member):
    response = api_client(user).patch(f"/api/v1/workspaces/{workspace_id}", json={"name": "Mine now"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


@pytest.mark.parametrize("action", list(OWNER_ACTIONS))
@pytest.mark.parametrize("stored", ["active", "disabled"])
def test_an_owner_of_a_disabled_workspace_keeps_only_viewing_and_administration(client, api_client, change, stored, action):
    owner, member, other = seed.users.create_user(), seed.users.create_user(), seed.users.create_user()
    ids = {"$member": member["user_id"], "$other": other["user_id"]}
    path = f"/api/v1/workspaces/{make_workspace(client, owner_user_id=owner['user_id'])['workspace_id']}"
    change(client, "POST", f"{path}/members", {"user_id": member["user_id"], "role": "member"})
    if stored == "disabled":
        assert client.patch(path, json={"status": "disabled"}).status_code == 200
    owner_client = api_client(owner)
    before = owner_client.get(path).json()
    method, suffix, body, success, revised = OWNER_ACTIONS[action]

    response = send(owner_client, method, path + suffix, {k: ids.get(v, v) for k, v in body.items()} if body else None, revised)

    after = owner_client.get(path).json()
    if stored == "disabled" and action in REFUSED_WHILE_DISABLED:
        assert response.status_code == 403 and response.json() == {"detail": {"code": "forbidden"}}
        assert after == before
    else:
        assert response.status_code == success
        assert took_effect(action, after, ids)


def test_disabling_withdraws_project_access_and_enabling_restores_it(client, api_client, admin_user, user, change):
    wid = make_workspace(client)["workspace_id"]
    side_project = seed.projects.create_project(admin_user, workspace_id=wid)
    change(client, "POST", f"/api/v1/workspaces/{wid}/members", {"user_id": user["user_id"], "role": "member"})
    change(client, "PUT", f"/api/v1/workspaces/{wid}/access/defaults", {"member": "dev"})
    member_client = api_client(user)
    permissions = f"/rbac/projects/{side_project['project_id']}/my-permissions"

    def can_read():
        return "project.document.read" in member_client.get(permissions).json().get("permissions", [])

    opened = can_read()
    client.patch(f"/api/v1/workspaces/{wid}", json={"status": "disabled"})
    closed = can_read()
    kept = client.get(f"/api/v1/workspaces/{wid}").json()
    grant = client.post(f"/rbac/users/{user['user_id']}/roles", params={"preview": "true"},
                        json={"project_id": side_project["project_id"], "role_id": "role_developer"})
    client.patch(f"/api/v1/workspaces/{wid}", json={"status": "active"})

    assert (opened, closed, can_read()) == (True, False, True)
    assert member_row(kept, user)["role"] == "member" and kept["access"]["defaults"]["member"] == "dev"
    assert grant.status_code == 409 and grant.json() == {"detail": {"code": "workspace_disabled"}}


@pytest.mark.parametrize("stored", ["active", "disabled"])
def test_an_empty_workspace_can_be_deleted_whatever_its_status(client, stored):
    created = make_workspace(client)
    if stored == "disabled":
        client.patch(f"/api/v1/workspaces/{created['workspace_id']}", json={"status": "disabled"})

    response = client.delete(f"/api/v1/workspaces/{created['workspace_id']}")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "workspace_id": created["workspace_id"]}
    assert client.get(f"/api/v1/workspaces/{created['workspace_id']}").status_code == 404


def test_a_workspace_with_members_cannot_be_deleted_until_they_are_removed(client, user, change):
    created = make_workspace(client)
    path = f"/api/v1/workspaces/{created['workspace_id']}"
    change(client, "POST", f"{path}/members", {"user_id": user["user_id"], "role": "member"})

    refused = client.delete(path)
    change(client, "DELETE", f"{path}/members/{user['user_id']}")
    deleted = client.delete(path)

    assert refused.status_code == 409
    assert refused.json() == {"detail": {"code": "workspace_not_empty", "projects": 0, "members": 1, "teams": 0}}
    assert deleted.status_code == 200 and client.get(path).status_code == 404


def test_the_default_workspace_cannot_be_deleted(client, workspace_id):
    response = client.delete(f"/api/v1/workspaces/{workspace_id}")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "default_workspace_locked"}}


def test_delete_of_an_unknown_workspace_is_not_found(client):
    response = client.delete("/api/v1/workspaces/no-such-workspace")

    assert response.status_code == 404


def test_delete_is_refused_to_someone_outside_the_workspace(user_client, client):
    created = make_workspace(client)

    response = user_client.delete(f"/api/v1/workspaces/{created['workspace_id']}")

    assert response.status_code == 403
