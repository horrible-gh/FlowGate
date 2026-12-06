"""RBAC reads (roles, permissions, own rights) and the judgment of the fixed roles."""
import pytest

from flowgate.account.identity.rbac import access, permission as permission_service, policies
from testkit import seed

VIEW = {"project.view", "project.document.read", "project.group.read", "project.git.read", "project.settings.read",
        "project.member.read"}
DEVELOP = {"project.document.create", "project.document.update", "project.run", "project.git.write", "project.storage.write"}
REVIEW = {"project.document.approve", "project.document.reject", "project.git.merge"}
MANAGE = {"project.document.delete", "project.group.manage", "project.settings.edit", "project.document_type.manage",
          "project.numbering.manage", "project.member.manage"}
ROLE_PERMISSIONS = {"role_admin": VIEW | DEVELOP | REVIEW | MANAGE, "role_developer": VIEW | DEVELOP,
                    "role_reviewer": VIEW | REVIEW, "role_viewer": set(VIEW)}
SYSTEM_PERMISSIONS = ("system.settings.read", "system.settings.manage", "system.user.read", "system.user.create",
                      "system.user.update", "system.user.disable", "system.user.assign_admin", "system.workspace.create")


def person_with(project, role_id):
    """A user holding ``role_id`` on ``project`` (no project role when None)."""
    roles = [{"project_id": project["project_id"], "role_id": role_id}] if role_id else []
    return seed.users.create_user(project_roles=roles)


def test_roles_are_listed_for_any_signed_in_user(user_client):
    response = user_client.get("/rbac/roles")

    assert response.status_code == 200
    assert {"role_admin", "role_developer", "role_reviewer", "role_viewer"} <= {row["role_id"] for row in response.json()}


def test_role_detail_returns_the_role(user_client):
    response = user_client.get("/rbac/roles/role_admin")

    assert response.status_code == 200
    assert response.json()["role_id"] == "role_admin"


def test_role_detail_of_an_unknown_role_is_not_found(user_client):
    response = user_client.get("/rbac/roles/role_nobody")

    assert response.status_code == 404
    assert response.json() == {"detail": "Role not found: role_nobody"}


def test_permissions_are_listed_with_their_ids(user_client):
    response = user_client.get("/rbac/permissions")

    assert response.status_code == 200
    assert {"system.user.read", "project.document.read"} <= {row["permission_id"] for row in response.json()}


def test_role_permissions_grow_with_the_role(user_client):
    admin = user_client.get("/rbac/roles/role_admin/permissions").json()
    viewer = user_client.get("/rbac/roles/role_viewer/permissions").json()
    unknown = user_client.get("/rbac/roles/role_nobody/permissions")

    assert len(admin) > len(viewer) > 0
    assert unknown.status_code == 200 and unknown.json() == []


@pytest.mark.parametrize("path", ["/rbac/roles", "/rbac/roles/role_admin", "/rbac/permissions",
                                  "/rbac/roles/role_admin/permissions", "/rbac/system/my-permissions"])
def test_role_and_permission_reads_need_a_session(anon_client, path):
    response = anon_client.get(path)

    assert response.status_code == 401


def test_a_user_reads_their_own_roles_and_an_administrator_reads_anyones(user_client, client, user):
    mine = user_client.get(f"/rbac/users/{user['user_id']}/roles")
    theirs = client.get(f"/rbac/users/{user['user_id']}/roles")

    assert mine.status_code == 200 and theirs.status_code == 200
    assert mine.json() == theirs.json()


def test_a_user_cannot_read_the_roles_of_someone_else(user_client, admin_user):
    response = user_client.get(f"/rbac/users/{admin_user['user_id']}/roles")

    assert response.status_code == 403
    assert response.json() == {"detail": "Permission denied: system.user.read"}


def test_project_members_list_direct_roles_for_a_manager_of_the_project(client, project, developer):
    response = client.get(f"/rbac/projects/{project['project_id']}/members")

    rows = response.json()
    assert response.status_code == 200
    assert [(row["user_id"], row["role_id"]) for row in rows] == [(developer["user_id"], "role_developer")]


def test_project_members_are_refused_to_someone_without_a_role_there(user_client, project):
    response = user_client.get(f"/rbac/projects/{project['project_id']}/members")

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_my_permissions_of_an_administrator_cover_every_permission(client, project):
    response = client.get(f"/rbac/projects/{project['project_id']}/my-permissions")

    body = response.json()
    assert response.status_code == 200
    assert body["is_admin"] is True and body["project_id"] == project["project_id"]
    assert {"system.user.read", "project.document.read"} <= set(body["permissions"])


def test_my_permissions_of_a_project_member_follow_the_role(api_client, project, developer):
    response = api_client(developer).get(f"/rbac/projects/{project['project_id']}/my-permissions")

    body = response.json()
    assert response.status_code == 200
    assert body["is_admin"] is False
    assert "project.document.read" in body["permissions"] and "system.user.read" not in body["permissions"]


def test_my_permissions_are_refused_to_someone_outside_the_project(user_client, project):
    response = user_client.get(f"/rbac/projects/{project['project_id']}/my-permissions")

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_my_system_permissions_belong_to_administrators_only(client, user_client):
    admin = client.get("/rbac/system/my-permissions")
    member = user_client.get("/rbac/system/my-permissions")
    every = sorted(row["permission_id"] for row in client.get("/rbac/permissions").json())

    assert admin.status_code == 200 and member.status_code == 200
    assert admin.json() == {"scope": "system", "permissions": every, "is_admin": True}
    assert "system.user.read" in every
    assert member.json() == {"scope": "system", "permissions": [], "is_admin": False}
    assert "__SYSTEM__" not in admin.text + member.text


def test_member_candidates_are_the_workspace_members_and_teams(client, project, linked_team, admin_user):
    response = client.get(f"/rbac/projects/{project['project_id']}/member-candidates")

    body = response.json()
    assert response.status_code == 200
    assert admin_user["user_id"] in {row["user_id"] for row in body["users"]}
    assert [row["team_id"] for row in body["teams"]] == [linked_team["team_id"]]


def test_member_candidates_of_an_unknown_project_are_not_found(client):
    response = client.get("/rbac/projects/no-such-project/member-candidates")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_member_candidates_are_refused_to_a_project_developer(api_client, project, developer):
    response = api_client(developer).get(f"/rbac/projects/{project['project_id']}/member-candidates")

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_team_roles_list_the_teams_that_hold_a_role_on_the_project(client, project, linked_team, change):
    change(client, "PUT", f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", {"role_id": "role_reviewer"})

    response = client.get(f"/rbac/projects/{project['project_id']}/team-roles")

    teams = response.json()["teams"]
    assert response.status_code == 200
    assert [(row["team_id"], row["role_id"]) for row in teams] == [(linked_team["team_id"], "role_reviewer")]


def test_team_roles_of_an_unknown_project_are_not_found(client):
    response = client.get("/rbac/projects/no-such-project/team-roles")

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_team_roles_are_refused_to_someone_without_a_role_there(user_client, project):
    response = user_client.get(f"/rbac/projects/{project['project_id']}/team-roles")

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}



@pytest.mark.parametrize("role_id", list(ROLE_PERMISSIONS))
def test_each_fixed_role_carries_exactly_its_project_permissions(user_client, role_id):
    response = user_client.get(f"/rbac/roles/{role_id}/permissions")

    held = {row["permission_id"] for row in response.json() if row["permission_id"].startswith("project.")}
    assert response.status_code == 200
    assert held == ROLE_PERMISSIONS[role_id]


@pytest.mark.parametrize("role_id", [*ROLE_PERMISSIONS, None], ids=[*ROLE_PERMISSIONS, "no-role"])
def test_every_project_permission_follows_the_role_held_on_that_project(project, role_id):
    pid = project["project_id"]
    person = person_with(project, role_id)
    every = set().union(*ROLE_PERMISSIONS.values())

    held = {permission for permission in every if access.can(person, pid, permission)}

    assert held == ROLE_PERMISSIONS.get(role_id, set())
    assert permission_service.get_user_permissions(person["user_id"], pid) == held
    assert not any(access.can(person, scope, permission) for scope in (None, pid) for permission in SYSTEM_PERMISSIONS)


def test_administrators_hold_everything_and_a_disabled_account_nothing(client, project):
    pid = project["project_id"]
    admin = seed.users.create_admin()
    viewer = person_with(project, "role_viewer")
    assert client.patch(f"/api/v1/users/{viewer['user_id']}", json={"is_active": 0}).status_code == 200

    assert access.can(admin, pid, "project.document.delete") and access.can(admin, None, "system.user.read")
    assert permission_service.get_user_permissions(viewer["user_id"], pid) == set()


def test_a_project_role_does_not_leak_into_the_system_permissions(api_client, project, developer):
    mine = api_client(developer)

    system = mine.get("/rbac/system/my-permissions").json()
    on_project = mine.get(f"/rbac/projects/{project['project_id']}/my-permissions").json()

    assert system == {"scope": "system", "permissions": [], "is_admin": False}
    assert set(on_project["permissions"]) == ROLE_PERMISSIONS["role_developer"]


@pytest.mark.parametrize("role_id,owner,status,allowed,reason", [
    ("role_admin", "other", "approved", True, "all"),
    ("role_developer", "own", "draft", True, "own.draft"),
    ("role_viewer", "own", "draft", True, "own.draft"),
    ("role_developer", "own", "in_review", False, None),
    ("role_developer", "other", "draft", False, None),
])
def test_deleting_a_document_follows_the_role_and_the_owner(project, role_id, owner, status, allowed, reason):
    person = person_with(project, role_id)
    document = {"owner_id": person["user_id"] if owner == "own" else "someone-else", "status": status}

    result = policies.can_delete_document(person["user_id"], project["project_id"], document)

    assert result.allowed is allowed
    assert reason is None or result.reason == reason


@pytest.mark.parametrize("role_id,document,allowed", [
    ("role_developer", {"status": "draft"}, True),
    ("role_developer", {"status": "approved", "doc_review_status": "approved"}, True),
    ("role_developer", {"status": "closed", "doc_review_status": "wf_done"}, False),
    ("role_viewer", {"status": "draft"}, False),
], ids=["editable", "approved-before-final", "after-final-approval", "no-update-right"])
def test_updating_a_document_needs_the_right_and_an_editable_document(project, role_id, document, allowed):
    person = person_with(project, role_id)

    result = policies.can_update_document(person["user_id"], project["project_id"], document)

    assert result.allowed is allowed


def test_evaluate_answers_simple_permissions_and_context_policies(project):
    viewer = person_with(project, "role_viewer")
    uid, pid = viewer["user_id"], project["project_id"]

    read = policies.evaluate(uid, pid, "project.document.read")
    create = policies.evaluate(uid, pid, "project.document.create")
    own_draft = policies.evaluate(uid, pid, "project.document.delete", context={"owner_id": uid, "status": "draft"})

    assert read.allowed is True and create.allowed is False
    assert own_draft.allowed is True and own_draft.reason == "own.draft"


def test_a_role_change_is_seen_by_the_next_request(client, api_client, project, member, change):
    pid, path = project["project_id"], f"/rbac/users/{member['user_id']}/roles"
    mine = api_client(member)

    def held():
        return set(mine.get(f"/rbac/projects/{pid}/my-permissions").json().get("permissions", []))

    seen = [held()]
    change(client, "POST", path, {"project_id": pid, "role_id": "role_developer"})
    seen.append(held())
    change(client, "POST", path, {"project_id": pid, "role_id": "role_viewer"})
    seen.append(held())
    change(client, "DELETE", f"{path}/{pid}")
    seen.append(held())

    assert seen == [set(), ROLE_PERMISSIONS["role_developer"], ROLE_PERMISSIONS["role_viewer"], set()]


def test_the_highest_of_the_direct_and_the_team_role_applies(client, api_client, project, member, linked_team, change):
    pid, tid = project["project_id"], linked_team["team_id"]
    change(client, "POST", f"/rbac/users/{member['user_id']}/roles", {"project_id": pid, "role_id": "role_reviewer"})
    change(client, "PUT", f"/api/v1/teams/{tid}/members/{member['user_id']}")
    change(client, "PUT", f"/rbac/projects/{pid}/team-roles/{tid}", {"role_id": "role_developer"})
    mine = api_client(member)

    both = mine.get(f"/rbac/projects/{pid}/my-permissions")
    change(client, "DELETE", f"/rbac/projects/{pid}/team-roles/{tid}")
    direct_only = mine.get(f"/rbac/projects/{pid}/my-permissions")

    assert set(both.json()["permissions"]) == ROLE_PERMISSIONS["role_developer"]
    assert set(direct_only.json()["permissions"]) == ROLE_PERMISSIONS["role_reviewer"]
