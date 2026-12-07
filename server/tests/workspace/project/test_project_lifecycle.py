"""Creating, listing, archiving and restoring projects."""
import pytest


def project_ids(response):
    return [row["project_id"] for row in response.json()["projects"]]


def test_create_project_returns_the_stored_project(client):
    response = client.post("/api/v1/projects", json={
        "project_name": "Alpha Site", "project_id": "alpha-site", "description": "First", "color": "#112233"})

    assert response.status_code == 201
    body = response.json()
    assert body["project_id"] == "alpha-site"
    assert body["project_name"] == "Alpha Site"
    assert body["description"] == "First"
    assert "alpha-site" in project_ids(client.get("/api/v1/projects"))


def test_create_project_without_an_id_derives_one_from_the_name(client):
    response = client.post("/api/v1/projects", json={"project_name": "Billing Portal"})

    assert response.status_code == 201
    derived = response.json()["project_id"]
    assert derived and derived in project_ids(client.get("/api/v1/projects"))


def test_create_project_without_credentials_is_refused(api_client):
    guest_client = api_client()

    response = guest_client.post("/api/v1/projects", json={"project_name": "Nobody Project"})

    assert response.status_code == 401


@pytest.mark.parametrize("payload", [
    {},
    {"project_name": "Bad Id Project", "project_id": "Bad Id!"},
])
def test_create_project_with_invalid_input_is_refused(client, payload):
    response = client.post("/api/v1/projects", json=payload)

    assert response.status_code == 422


def test_create_project_with_a_taken_name_reports_the_name_conflict(client, project):
    response = client.post("/api/v1/projects", json={"project_name": project["project_name"], "project_id": "other-id"})

    assert response.status_code == 422
    assert "project_name_conflict" in response.text


def test_create_project_with_a_taken_id_reports_the_id_conflict(client, project):
    response = client.post("/api/v1/projects", json={
        "project_name": "A Brand New Name", "project_id": project["project_id"]})

    assert response.status_code == 422
    assert "project_id_conflict" in response.text


def test_create_project_over_an_archived_one_reports_the_archived_conflict(client, project):
    assert client.post(f"/api/v1/projects/{project['project_id']}/archive").status_code == 200

    response = client.post("/api/v1/projects", json={"project_name": project["project_name"]})

    assert response.status_code == 422
    assert "project_archived_conflict" in response.text


def test_list_projects_shows_active_ones_and_their_capabilities(client, project):
    response = client.get("/api/v1/projects")

    assert response.status_code == 200
    row = next(row for row in response.json()["projects"] if row["project_id"] == project["project_id"])
    assert row["modules"] == []
    assert row["capabilities"]


def test_list_projects_hides_projects_the_caller_has_no_role_on(api_client, outsider, project):
    response = api_client(outsider).get("/api/v1/projects")

    assert response.status_code == 200
    assert project["project_id"] not in project_ids(response)


def test_list_projects_status_filter_separates_active_from_archived(client, project):
    client.post(f"/api/v1/projects/{project['project_id']}/archive")

    active = client.get("/api/v1/projects")
    inactive = client.get("/api/v1/projects", params={"status": "inactive"})
    everything = client.get("/api/v1/projects", params={"status": "all"})

    assert project["project_id"] not in project_ids(active)
    assert project["project_id"] in project_ids(inactive)
    assert project["project_id"] in project_ids(everything)


def test_list_projects_with_an_unknown_status_is_refused(client):
    response = client.get("/api/v1/projects", params={"status": "bogus"})

    assert response.status_code == 422


def test_list_projects_without_credentials_is_refused(api_client):
    guest_client = api_client()

    response = guest_client.get("/api/v1/projects")

    assert response.status_code == 401


def test_capabilities_of_a_project_are_returned(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/capabilities")

    assert response.status_code == 200
    assert response.json()["project_id"] == project["project_id"]
    assert response.json()["capabilities"]


def test_capabilities_are_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/projects/{project['project_id']}/capabilities")

    assert response.status_code == 403


@pytest.mark.parametrize("project_id", ["no-such-project", "__SYSTEM__"])
def test_capabilities_of_a_missing_project_are_not_found(client, project_id):
    response = client.get(f"/api/v1/projects/{project_id}/capabilities")

    assert response.status_code == 404


def test_patch_status_archives_and_restores_a_project(client, project):
    pid = project["project_id"]

    archived = client.patch(f"/api/v1/projects/{pid}/status", json={"is_active": False})
    restored = client.patch(f"/api/v1/projects/{pid}/status", json={"status": "active"})

    assert archived.status_code == 200 and not archived.json()["is_active"]
    assert restored.status_code == 200 and restored.json()["is_active"]


def test_archive_then_restore_routes_flip_the_project_state(client, project):
    archived = client.post(f"/api/v1/projects/{project['project_id']}/archive")
    listed_inactive = client.get("/api/v1/projects", params={"status": "inactive"})
    restored = client.post(f"/api/v1/projects/{project['project_id']}/restore")

    assert archived.status_code == 200 and not archived.json()["is_active"]
    assert project["project_id"] in project_ids(listed_inactive)
    assert restored.status_code == 200 and restored.json()["is_active"]


@pytest.mark.parametrize("payload", [{}, {"status": "all"}, {"status": "bogus"}])
def test_patch_status_with_unusable_input_is_refused(client, project, payload):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/status", json=payload)

    assert response.status_code == 422


def test_status_changes_of_a_missing_project_are_not_found(client):
    patched = client.patch("/api/v1/projects/ghost-project/status", json={"is_active": False})
    archived = client.post("/api/v1/projects/ghost-project/archive")
    restored = client.post("/api/v1/projects/ghost-project/restore")

    assert [patched.status_code, archived.status_code, restored.status_code] == [404, 404, 404]


def test_status_changes_are_refused_without_a_role_on_the_project(api_client, client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    patched = outsider_client.patch(f"/api/v1/projects/{pid}/status", json={"is_active": False})
    archived = outsider_client.post(f"/api/v1/projects/{pid}/archive")
    restored = outsider_client.post(f"/api/v1/projects/{pid}/restore")

    assert [patched.status_code, archived.status_code, restored.status_code] == [403, 403, 403]
    rows = client.get("/api/v1/projects").json()["projects"]
    assert next(row["is_active"] for row in rows if row["project_id"] == project["project_id"])
