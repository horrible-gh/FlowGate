"""The project role routes of the user administration: /api/v1/users/{uid}/project-roles."""
import pytest


@pytest.mark.parametrize("asked,stored", [("role_reviewer", "role_reviewer"), ("role_worker", "role_developer")],
                         ids=["fixed-role", "old-alias"])
def test_users_route_grants_a_role_through_the_same_change(client, project, member, revision_of, asked, stored):
    body = {"project_id": project["project_id"], "role_id": asked}
    revision = revision_of(client, "POST", f"/api/v1/users/{member['user_id']}/project-roles", body)

    response = client.post(f"/api/v1/users/{member['user_id']}/project-roles", params={"revision": revision}, json=body)

    assert response.status_code == 201
    listed = client.get(f"/api/v1/users/{member['user_id']}/project-roles").json()["roles"]
    assert (project["project_id"], stored) in [(row["project_id"], row["role_id"]) for row in listed]


def test_users_route_refuses_an_unusable_role(client, project, member):
    body = {"project_id": project["project_id"], "role_id": "role_nobody"}

    response = client.post(f"/api/v1/users/{member['user_id']}/project-roles", params={"preview": "true"}, json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "role_invalid"}}


def test_users_route_stops_an_unknown_project_before_the_handler(client, member):
    response = client.post(f"/api/v1/users/{member['user_id']}/project-roles", params={"preview": "true"},
                           json={"project_id": "no-such-project", "role_id": "role_developer"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_users_route_needs_a_revision(client, project, member):
    response = client.post(f"/api/v1/users/{member['user_id']}/project-roles", json={"project_id": project["project_id"], "role_id": "role_developer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    roles = client.get(f"/api/v1/users/{member['user_id']}/project-roles").json()["roles"]
    assert [row for row in roles if row["project_id"] == project["project_id"]] == []


def test_users_route_rejects_an_incomplete_body(client, project, member):
    response = client.post(f"/api/v1/users/{member['user_id']}/project-roles", json={"project_id": project["project_id"]})

    assert response.status_code == 422


def test_users_route_lists_project_roles(client, project, developer):
    response = client.get(f"/api/v1/users/{developer['user_id']}/project-roles")

    roles = response.json()["roles"]
    assert response.status_code == 200
    assert (project["project_id"], "role_developer") in [(row["project_id"], row["role_id"]) for row in roles]


def test_users_route_revokes_a_project_role(client, project, developer, revision_of):
    path = f"/api/v1/users/{developer['user_id']}/project-roles/{project['project_id']}"
    revision = revision_of(client, "DELETE", path)

    response = client.delete(f"/api/v1/users/{developer['user_id']}/project-roles/{project['project_id']}", params={"revision": revision})

    assert response.status_code == 200
    remaining = client.get(f"/api/v1/users/{developer['user_id']}/project-roles").json()["roles"]
    assert project["project_id"] not in [row["project_id"] for row in remaining]


def test_users_route_keeps_the_last_project_administrator(client, project, project_admin, workspace_id, change):
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"owner": "none", "admin": "none"})

    response = client.delete(f"/api/v1/users/{project_admin['user_id']}/project-roles/{project['project_id']}", params={"preview": "true"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "last_project_admin"}}


def test_users_project_role_routes_are_for_system_administrators(user_client, project, developer):
    listed = user_client.get(f"/api/v1/users/{developer['user_id']}/project-roles")
    granted = user_client.post(f"/api/v1/users/{developer['user_id']}/project-roles", json={"project_id": project["project_id"], "role_id": "role_viewer"})
    revoked = user_client.delete(f"/api/v1/users/{developer['user_id']}/project-roles/{project['project_id']}")

    assert [listed.status_code, granted.status_code, revoked.status_code] == [403, 403, 403]
