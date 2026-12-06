"""Changing direct project roles through /rbac/users/{uid}/roles.

Every change is applied against the revision a preview of the same request reports.
"""
import pytest

from testkit import seed


def project_roles(client, user_id):
    """The roles of one user on real projects; every user also holds the implicit system worker role."""
    roles = client.get(f"/rbac/users/{user_id}/roles").json()
    return [row for row in roles if row["project_id"] != "__SYSTEM__"]


def make_last_admin(client, workspace_id, change):
    """Stop the workspace defaults from making anyone else a project administrator."""
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"owner": "none", "admin": "none"})


def test_preview_reports_the_impact_and_changes_nothing(client, project, member):
    body = {"project_id": project["project_id"], "role_id": "role_developer"}

    preview = client.post(f"/rbac/users/{member['user_id']}/roles", params={"preview": "true"}, json=body)

    impact = preview.json()["impact"]
    assert preview.status_code == 201
    assert [(row["user_id"], row["before"], row["after"]) for row in impact] == [(member["user_id"], None, "role_developer")]
    assert "project.document.read" in impact[0]["gained"]
    assert project_roles(client, member["user_id"]) == []


def test_assign_with_the_previewed_revision_grants_the_role(client, project, member, revision_of):
    body = {"project_id": project["project_id"], "role_id": "role_developer"}
    revision = revision_of(client, "POST", f"/rbac/users/{member['user_id']}/roles", body)

    response = client.post(f"/rbac/users/{member['user_id']}/roles", params={"revision": revision}, json=body)

    assert response.status_code == 201
    assert response.json()["revision"] == revision + 1
    roles = project_roles(client, member["user_id"])
    assert [(row["project_id"], row["role_id"]) for row in roles] == [(project["project_id"], "role_developer")]


def test_assign_without_a_revision_is_a_conflict(client, project, member):
    response = client.post(f"/rbac/users/{member['user_id']}/roles", json={"project_id": project["project_id"], "role_id": "role_developer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert project_roles(client, member["user_id"]) == []


def test_assign_with_a_stale_revision_is_a_conflict_and_a_fresh_preview_retries(client, project, member, revision_of, change):
    body = {"project_id": project["project_id"], "role_id": "role_developer"}
    stale = revision_of(client, "POST", f"/rbac/users/{member['user_id']}/roles", body)
    client.post(f"/rbac/users/{member['user_id']}/roles", params={"revision": stale}, json=body)

    response = client.post(f"/rbac/users/{member['user_id']}/roles", params={"revision": stale}, json={**body, "role_id": "role_reviewer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert [row["role_id"] for row in project_roles(client, member["user_id"])] == ["role_developer"]

    change(client, "POST", f"/rbac/users/{member['user_id']}/roles", {**body, "role_id": "role_reviewer"})
    assert [row["role_id"] for row in project_roles(client, member["user_id"])] == ["role_reviewer"]


@pytest.mark.parametrize("changes,status,code", [
    ({"role_id": "role_nobody"}, 422, "role_invalid"),
    ({"project_id": "__SYSTEM__"}, 403, "forbidden"),
])
def test_assign_with_an_unusable_role_or_project_is_refused(client, project, member, changes, status, code):
    body = {"project_id": project["project_id"], "role_id": "role_developer", **changes}

    response = client.post(f"/rbac/users/{member['user_id']}/roles", params={"preview": "true"}, json=body)

    assert response.status_code == status
    assert response.json() == {"detail": {"code": code}}


def test_assign_on_an_unknown_project_is_stopped_before_the_handler(client, member):
    response = client.post(f"/rbac/users/{member['user_id']}/roles", params={"preview": "true"},
                           json={"project_id": "no-such-project", "role_id": "role_developer"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("actor", ["system-admin", "project-admin"])
def test_assign_to_someone_outside_the_workspace_is_refused(client, api_client, project, project_admin, user, actor):
    acting_client = client if actor == "system-admin" else api_client(project_admin)

    response = acting_client.post(f"/rbac/users/{user['user_id']}/roles", params={"preview": "true"},
                           json={"project_id": project["project_id"], "role_id": "role_developer"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "not_workspace_member"}}
    assert project_roles(client, user["user_id"]) == []


def test_assign_with_an_incomplete_body_is_a_validation_error(client, member):
    response = client.post(f"/rbac/users/{member['user_id']}/roles", json={"role_id": "role_developer"})

    assert response.status_code == 422


def test_a_project_administrator_may_assign_roles_but_a_developer_may_not(api_client, project, member, project_admin, developer):
    body = {"project_id": project["project_id"], "role_id": "role_reviewer"}

    allowed = api_client(project_admin).post(f"/rbac/users/{member['user_id']}/roles", params={"preview": "true"}, json=body)
    refused = api_client(developer).post(f"/rbac/users/{member['user_id']}/roles", params={"preview": "true"}, json=body)

    assert allowed.status_code == 201
    assert refused.status_code == 403
    assert refused.json() == {"detail": {"code": "forbidden"}}


def test_revoke_removes_the_role(client, project, developer, revision_of):
    path = f"/rbac/users/{developer['user_id']}/roles/{project['project_id']}"
    revision = revision_of(client, "DELETE", path)

    response = client.delete(f"/rbac/users/{developer['user_id']}/roles/{project['project_id']}", params={"revision": revision})

    assert response.status_code == 200
    assert response.json()["revision"] == revision + 1
    assert project_roles(client, developer["user_id"]) == []


def test_revoke_without_a_revision_is_a_conflict(client, project, developer):
    response = client.delete(f"/rbac/users/{developer['user_id']}/roles/{project['project_id']}")

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert [row["role_id"] for row in project_roles(client, developer["user_id"])] == ["role_developer"]


def test_revoke_on_an_unknown_project_is_not_found(client, developer):
    response = client.delete(f"/rbac/users/{developer['user_id']}/roles/no-such-project", params={"preview": "true"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_the_last_project_administrator_cannot_be_revoked(client, project, project_admin, workspace_id, change):
    make_last_admin(client, workspace_id, change)

    response = client.delete(f"/rbac/users/{project_admin['user_id']}/roles/{project['project_id']}", params={"preview": "true"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_project_admin"}}


def test_the_last_project_administrator_cannot_be_given_a_weaker_role(client, project, project_admin, workspace_id, change):
    make_last_admin(client, workspace_id, change)
    body = {"project_id": project["project_id"], "role_id": "role_viewer"}

    response = client.post(f"/rbac/users/{project_admin['user_id']}/roles", params={"preview": "true"}, json=body)

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_project_admin"}}
    assert [row["role_id"] for row in project_roles(client, project_admin["user_id"])] == ["role_admin"]


def test_revoke_is_refused_to_a_developer(api_client, project, developer, project_admin):
    response = api_client(developer).delete(f"/rbac/users/{project_admin['user_id']}/roles/{project['project_id']}", params={"preview": "true"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


@pytest.mark.parametrize("steps,final", [
    ((("assign", "role_developer"),), "role_developer"),
    ((("assign", "role_viewer"), ("assign", "role_admin")), "role_admin"),
    ((("assign", "role_developer"), ("assign", "role_reviewer")), "role_reviewer"),
    ((("assign", "role_developer"), ("assign", "role_viewer")), "role_viewer"),
    ((("assign", "role_developer"), ("revoke",)), None),
    ((("assign", "role_developer"), ("revoke",), ("assign", "role_reviewer")), "role_reviewer"),
], ids=["grant", "upgrade", "replace", "downgrade", "revoke", "grant-again-after-revoke"])
def test_direct_role_transitions(client, project, member, change, steps, final):
    uid, pid = member["user_id"], project["project_id"]
    for step in steps:
        if step[0] == "assign":
            change(client, "POST", f"/rbac/users/{uid}/roles", {"project_id": pid, "role_id": step[1]})
        else:
            change(client, "DELETE", f"/rbac/users/{uid}/roles/{pid}")

    roles = project_roles(client, uid)

    assert [row["role_id"] for row in roles] == ([final] if final else [])


def test_assign_in_a_disabled_workspace_is_refused(client, admin_user, user):
    created = client.post("/api/v1/workspaces", json={"name": "Closing Space"})
    assert created.status_code == 201, created.text
    workspace = created.json()["workspace_id"]
    project = seed.projects.create_project(admin_user, workspace_id=workspace)
    assert client.patch(f"/api/v1/workspaces/{workspace}", json={"status": "disabled"}).status_code == 200

    response = client.post(f"/rbac/users/{user['user_id']}/roles", params={"preview": "true"},
                           json={"project_id": project["project_id"], "role_id": "role_developer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "workspace_disabled"}}
