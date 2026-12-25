"""GET /me/capabilities: the permission reads of a screen in one request, each part as its own route answers it."""
import json
import logging
import sqlite3

import pytest

from testkit import seed
from testkit.fakes.permission_reads import get_as_sent, permission_reads  # noqa: F401  (fixture)

PATH = "/api/v1/me/capabilities"
LOGGER = "flowgate.app.http.capability_routes"
UNAVAILABLE = {"status": 503, "body": "Service Temporarily Unavailable"}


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


def test_a_worker_token_gets_the_answers_of_the_single_routes(api_client, storage_root, admin_user, project):
    document = seed.documents.create_document(seed.flows.create_flow(project), admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])
    other = seed.projects.create_project(admin_user)

    for asked in (project, other):
        response = worker.get(PATH, params={
            "capability_project": asked["project_id"], "projects": "true", "workspaces": "true"})

        assert response.status_code == 200
        assert response.json() == as_parts(
            me=worker.get("/auth/me"), project=worker.get(f"/api/v1/projects/{asked['project_id']}/capabilities"),
            projects=worker.get("/api/v1/projects?status=active"), workspaces=worker.get("/api/v1/workspaces"))
    assert response.json()["project"] == {"status": 403, "body": {"detail": "Worker project mismatch"}}


def test_a_part_that_fails_is_logged_and_leaves_the_others_answered(client, permission_reads, caplog):  # noqa: F811
    permission_reads.fail("workspaces", RuntimeError("injected"))
    caplog.set_level(logging.ERROR, logger=LOGGER)

    response = client.get(PATH, params={"projects": "true", "workspaces": "true"})

    assert response.status_code == 200
    parts = response.json()
    assert parts["workspaces"] == {"status": 500, "body": "Internal Server Error"}
    assert parts["me"]["status"] == parts["projects"]["status"] == 200
    assert [entry.getMessage() for entry in caplog.records if entry.name == LOGGER] == [
        "permission read failed: part=workspaces"]


def test_a_database_lost_from_the_start_refuses_the_whole_request(client, permission_reads):  # noqa: F811
    for part in ("me", "workspaces"):
        permission_reads.fail(part, sqlite3.OperationalError("injected"))

    response = client.get(PATH, params={"workspaces": "true"})

    assert (response.status_code, response.text) == (503, "Service Temporarily Unavailable")
    assert response.headers["Retry-After"] == "1"


@pytest.mark.parametrize("error", [None, sqlite3.OperationalError("injected")], ids=["slow", "database-lost"])
def test_a_ready_part_is_sent_before_a_slow_one_ends(client, permission_reads, error):  # noqa: F811
    release = permission_reads.hold("workspaces", error)
    chunks = []

    def on_chunk(chunk):
        chunks.append(chunk)
        release()

    status = get_as_sent(client, PATH, "workspaces=true", on_chunk)

    assert status == 200
    assert b'"me"' in chunks[0] and b'"workspaces"' not in chunks[0]
    parts = json.loads(b"".join(chunks))
    assert list(parts) == ["me", "workspaces"] and parts["me"]["status"] == 200
    if error is None:
        assert parts["workspaces"] == as_parts(workspaces=client.get("/api/v1/workspaces"))["workspaces"]
    else:
        assert parts["workspaces"] == UNAVAILABLE
