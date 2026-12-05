"""Project settings and paths, source mode, storage root and numbering jobs."""
import pytest

from testkit import seed


def test_settings_of_a_project_are_readable_on_both_paths(client, project):
    pid = project["project_id"]

    settings = client.get(f"/api/v1/projects/{pid}/settings")
    paths = client.get(f"/api/v1/projects/{pid}/paths")

    assert settings.status_code == 200 and isinstance(settings.json(), dict)
    assert paths.status_code == 200 and paths.json() == settings.json()


def test_patch_settings_is_stored_and_read_back(client, project):
    pid = project["project_id"]

    patched = client.patch(f"/api/v1/projects/{pid}/settings", json={"tr_self_check_enabled": False})

    assert patched.status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/settings").json()["tr_self_check_enabled"] is False


def test_patch_paths_alias_updates_the_same_settings(client, project):
    pid = project["project_id"]

    patched = client.patch(f"/api/v1/projects/{pid}/paths", json={"source_mode_override": "remote"})

    assert patched.status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/settings").json()["source_mode_override"] == "remote"


def test_patch_settings_with_an_unknown_source_mode_is_refused(client, project):
    pid = project["project_id"]

    response = client.patch(f"/api/v1/projects/{pid}/settings", json={"source_mode_override": "cloud"})

    assert response.status_code == 422
    assert "source_mode_override" in response.text


def test_patch_settings_with_a_wrongly_typed_value_is_refused(client, project):
    pid = project["project_id"]

    response = client.patch(f"/api/v1/projects/{pid}/settings", json={"digits_group": "many"})

    assert response.status_code == 422


def test_settings_are_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    read = outsider_client.get(f"/api/v1/projects/{pid}/settings")
    paths = outsider_client.get(f"/api/v1/projects/{pid}/paths")
    write = outsider_client.patch(f"/api/v1/projects/{pid}/settings", json={"tr_self_check_enabled": False})
    alias = outsider_client.patch(f"/api/v1/projects/{pid}/paths", json={"tr_self_check_enabled": False})

    assert [read.status_code, paths.status_code, write.status_code, alias.status_code] == [403] * 4


def test_storage_root_of_a_project_is_described(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/storage-root")

    assert response.status_code == 200
    assert isinstance(response.json(), dict) and response.json()


def test_storage_root_of_a_missing_project_is_not_found(client):
    response = client.get("/api/v1/projects/ghost-project/storage-root")

    assert response.status_code == 404


def test_storage_root_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/projects/{project['project_id']}/storage-root")

    assert response.status_code == 403


def test_global_source_mode_is_read_and_replaced(client):
    changed = client.put("/api/v1/settings/mode", json={"mode": "local"})
    read = client.get("/api/v1/settings/mode")

    assert changed.status_code == 200
    assert read.status_code == 200
    assert read.json()["ok"] is True and read.json()["scope"] == "global" and read.json()["mode"] == "local"


def test_global_source_mode_with_an_unknown_mode_is_refused(client):
    response = client.put("/api/v1/settings/mode", json={"mode": "cloud"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_global_source_mode_is_for_administrators_only(api_client, outsider):
    outsider_client = api_client(outsider)

    read = outsider_client.get("/api/v1/settings/mode")
    write = outsider_client.put("/api/v1/settings/mode", json={"mode": "local"})

    assert [read.status_code, write.status_code] == [403, 403]


def test_project_source_mode_override_is_set_and_cleared(client, project):
    pid = project["project_id"]

    set_remote = client.put(f"/api/v1/settings/project/{pid}/mode", json={"override": "remote"})
    during = client.get(f"/api/v1/settings/project/{pid}/mode")
    cleared = client.put(f"/api/v1/settings/project/{pid}/mode", json={"override": None})
    after = client.get(f"/api/v1/settings/project/{pid}/mode")

    assert set_remote.status_code == 200 and during.status_code == 200
    assert "remote" in during.text
    assert cleared.status_code == 200 and after.status_code == 200
    assert after.text != during.text


def test_project_source_mode_with_an_unknown_override_is_refused(client, project):
    response = client.put(f"/api/v1/settings/project/{project['project_id']}/mode", json={"override": "cloud"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_project_source_mode_of_a_missing_project_is_not_found(client):
    read = client.get("/api/v1/settings/project/ghost-project/mode")
    write = client.put("/api/v1/settings/project/ghost-project/mode", json={"override": "remote"})

    assert [read.status_code, write.status_code] == [404, 404]


def test_project_source_mode_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    read = outsider_client.get(f"/api/v1/settings/project/{pid}/mode")
    write = outsider_client.put(f"/api/v1/settings/project/{pid}/mode", json={"override": "remote"})

    assert [read.status_code, write.status_code] == [403, 403]


def test_numbering_impact_counts_the_projects_flows_and_documents(client, admin_user, project):
    flow = seed.flows.create_flow(project)
    seed.documents.create_document(flow, admin_user)

    response = client.get(f"/api/v1/projects/{project['project_id']}/numbering/impact")

    assert response.status_code == 200
    assert response.json() == {"documents": 1, "groups": 1, "sub_groups": 0}


def test_numbering_impact_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.get(f"/api/v1/projects/{project['project_id']}/numbering/impact")

    assert response.status_code == 403


def test_numbering_migrate_queues_one_job_and_refuses_a_second(client, project):
    pid = project["project_id"]
    body = {"target": "group", "from_width": 4, "to_width": 5}

    first = client.post(f"/api/v1/projects/{pid}/numbering/migrate", json=body)
    second = client.post(f"/api/v1/projects/{pid}/numbering/migrate", json=body)

    assert first.status_code == 202
    assert first.json()["job"]["status"] == "queued"
    assert second.status_code == 409
    assert "already has a numbering job" in second.text


def test_numbering_migrate_with_an_incomplete_body_is_refused(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate", json={"target": "group"})

    assert response.status_code == 422


def test_numbering_migrate_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate",
                                    json={"target": "group", "from_width": 4, "to_width": 5})

    assert response.status_code == 403


def test_numbering_verify_reports_on_the_project(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/numbering/verify")

    assert response.status_code == 200
    assert isinstance(response.json(), dict)


def test_numbering_verify_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.post(f"/api/v1/projects/{project['project_id']}/numbering/verify")

    assert response.status_code == 403


def test_job_status_returns_a_queued_numbering_job(client, project):
    queued = client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate",
                         json={"target": "group", "from_width": 4, "to_width": 5})
    job = queued.json()["job"]
    job_id = job.get("id", job.get("job_id"))

    response = client.get(f"/api/v1/jobs/{job_id}/status")

    assert response.status_code == 200
    assert response.json()["status"] == "queued"


def test_job_status_of_a_missing_job_is_not_found(client):
    response = client.get("/api/v1/jobs/987654/status")

    assert response.status_code == 404


def test_job_status_without_credentials_is_refused(api_client):
    guest_client = api_client()

    response = guest_client.get("/api/v1/jobs/1/status")

    assert response.status_code == 401


@pytest.mark.parametrize("body", [{"new_root": "/tmp/elsewhere", "confirm": False}, {"new_root": "  ", "confirm": True}])
def test_storage_migrate_without_confirmation_or_target_is_refused(client, project, body):
    response = client.post(f"/api/v1/projects/{project['project_id']}/storage/migrate", json=body)

    assert response.status_code == 422


def test_storage_migrate_is_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)

    response = outsider_client.post(f"/api/v1/projects/{project['project_id']}/storage/migrate",
                                    json={"new_root": "/tmp/elsewhere", "confirm": True})

    assert response.status_code == 403


def test_patch_paths_alias_with_an_unknown_source_mode_is_refused(client, project):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/paths", json={"source_mode_override": "cloud"})

    assert response.status_code == 422
    assert "source_mode_override" in response.text
