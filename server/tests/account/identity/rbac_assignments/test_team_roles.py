"""Team roles on a project through /rbac/projects/{pid}/team-roles."""
import pytest

from testkit import seed


def held_roles(client, project_id):
    teams = client.get(f"/rbac/projects/{project_id}/team-roles").json()["teams"]
    return [(row["team_id"], row["role_id"]) for row in teams]


def test_a_team_role_is_set_listed_and_removed(client, project, linked_team, revision_of):
    pid, tid = project["project_id"], linked_team["team_id"]
    body = {"role_id": "role_reviewer"}
    revision = revision_of(client, "PUT", f"/rbac/projects/{pid}/team-roles/{tid}", body)

    assigned = client.put(f"/rbac/projects/{pid}/team-roles/{tid}", params={"revision": revision}, json=body)
    held = held_roles(client, pid)
    revoke_revision = revision_of(client, "DELETE", f"/rbac/projects/{pid}/team-roles/{tid}")
    revoked = client.delete(f"/rbac/projects/{pid}/team-roles/{tid}", params={"revision": revoke_revision})

    assert assigned.status_code == 200 and assigned.json()["revision"] == revision + 1
    assert held == [(tid, "role_reviewer")]
    assert revoked.status_code == 200
    assert held_roles(client, pid) == []


def test_a_team_role_change_with_a_stale_revision_is_a_conflict(client, project, linked_team, revision_of, change):
    path = f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}"
    stale = revision_of(client, "PUT", path, {"role_id": "role_reviewer"})
    change(client, "PUT", path, {"role_id": "role_viewer"})

    response = client.put(path, params={"revision": stale}, json={"role_id": "role_reviewer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert held_roles(client, project["project_id"]) == [(linked_team["team_id"], "role_viewer")]


def test_a_team_role_with_an_unusable_role_is_refused(client, project, linked_team):
    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", params={"preview": "true"}, json={"role_id": "role_nobody"})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "role_invalid"}}


def test_a_team_outside_the_workspace_cannot_hold_a_role(client, project, team):
    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/{team['team_id']}", params={"preview": "true"}, json={"role_id": "role_viewer"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "team_outside_workspace"}}


def test_a_disabled_team_cannot_get_a_role(client, project, linked_team, change):
    change(client, "POST", f"/api/v1/teams/{linked_team['team_id']}/disable")

    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", params={"preview": "true"}, json={"role_id": "role_viewer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "team_disabled"}}
    assert held_roles(client, project["project_id"]) == []


def test_a_team_role_for_an_unknown_team_is_not_found(client, project):
    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/no-such-team", params={"preview": "true"}, json={"role_id": "role_viewer"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "team_not_found"}}


def test_a_team_role_needs_a_role_in_the_body(client, project, linked_team):
    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", json={})

    assert response.status_code == 422


def test_team_role_changes_are_refused_to_a_developer(api_client, project, linked_team, developer):
    put = api_client(developer).put(f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", params={"preview": "true"}, json={"role_id": "role_viewer"})
    delete = api_client(developer).delete(f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", params={"preview": "true"})

    assert (put.status_code, delete.status_code) == (403, 403)


@pytest.mark.parametrize("steps,final", [
    ((("put", "role_developer"),), "role_developer"),
    ((("put", "role_developer"), ("put", "role_reviewer")), "role_reviewer"),
    ((("put", "role_admin"), ("put", "role_viewer")), "role_viewer"),
    ((("put", "role_developer"), ("delete",)), None),
    ((("put", "role_developer"), ("delete",), ("put", "role_viewer")), "role_viewer"),
], ids=["grant", "replace", "downgrade", "revoke", "grant-again-after-revoke"])
def test_team_role_transitions(client, project, linked_team, change, steps, final):
    pid, tid = project["project_id"], linked_team["team_id"]
    for step in steps:
        if step[0] == "put":
            change(client, "PUT", f"/rbac/projects/{pid}/team-roles/{tid}", {"role_id": step[1]})
        else:
            change(client, "DELETE", f"/rbac/projects/{pid}/team-roles/{tid}")

    assert held_roles(client, pid) == ([(tid, final)] if final else [])


def test_a_team_role_in_a_disabled_workspace_is_refused(client, admin_user, team):
    created = client.post("/api/v1/workspaces", json={"name": "Closing Space"})
    assert created.status_code == 201, created.text
    workspace = created.json()["workspace_id"]
    project = seed.projects.create_project(admin_user, workspace_id=workspace)
    assert client.patch(f"/api/v1/workspaces/{workspace}", json={"status": "disabled"}).status_code == 200

    response = client.put(f"/rbac/projects/{project['project_id']}/team-roles/{team['team_id']}", params={"preview": "true"},
                          json={"role_id": "role_viewer"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "workspace_disabled"}}
