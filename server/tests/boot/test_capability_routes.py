"""GET /me/capabilities: the permission reads of a screen in one request, each part as its own route answers it."""
import pytest

from testkit import seed


def as_parts(**singles):
    return {name: {"status": single.status_code, "body": single.json()} for name, single in singles.items()}


@pytest.mark.parametrize("is_admin", [True, False])
def test_every_part_equals_its_own_route(api_client, admin_user, project, viewer, is_admin):
    unseen = seed.projects.create_project(admin_user)["project_id"]
    client = api_client(admin_user if is_admin else viewer)

    response = client.get("/api/v1/me/capabilities", params={
        "capability_project": project["project_id"], "projects": "true", "workspaces": "true"})
    me = client.get("/auth/me")
    own = client.get(f"/api/v1/projects/{project['project_id']}/capabilities")
    projects = client.get("/api/v1/projects?status=active")
    workspaces = client.get("/api/v1/workspaces")

    assert response.status_code == 200
    assert [single.status_code for single in (me, own, projects, workspaces)] == [200] * 4
    assert response.json() == as_parts(me=me, project=own, projects=projects, workspaces=workspaces)
    listed = [row["project_id"] for row in response.json()["projects"]["body"]["projects"]]
    assert project["project_id"] in listed and (unseen in listed) is is_admin


def test_a_project_the_caller_may_not_see_is_refused_alone(api_client, project, outsider):
    client = api_client(outsider)

    response = client.get("/api/v1/me/capabilities", params={
        "capability_project": project["project_id"], "projects": "true", "workspaces": "true"})
    own = client.get(f"/api/v1/projects/{project['project_id']}/capabilities")

    assert response.status_code == 200
    parts = response.json()
    assert {name: part["status"] for name, part in parts.items()} == {
        "me": 200, "project": 403, "projects": 200, "workspaces": 200}
    assert parts["project"] == as_parts(project=own)["project"]


def test_only_the_user_is_answered_when_nothing_else_is_asked(client, admin_user):
    response = client.get("/api/v1/me/capabilities")

    assert response.status_code == 200
    assert list(response.json()) == ["me"]
    assert response.json()["me"]["body"]["user_id"] == admin_user["user_id"]


def test_a_request_without_a_token_is_refused(api_client):
    response = api_client().get("/api/v1/me/capabilities")

    assert response.status_code == 401
