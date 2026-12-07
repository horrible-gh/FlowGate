"""Creating modules (Groups) and the refusals every module route shares."""
import pytest


def add_module(client, project_id, name="core", title=None):
    response = client.post(f"/api/v1/projects/{project_id}/modules", json={"name": name, "title": title})
    assert response.status_code == 201, response.text
    return response.json()


def test_create_module_returns_the_module_and_defaults_the_title_to_its_name(client, project):
    created = add_module(client, project["project_id"], name="core")

    assert created["ok"] is True and created["module_id"] == f"{project['project_id']}:core"
    assert created["name"] == "core" and created["title"] == "core"


def test_create_module_keeps_a_given_title(client, project):
    created = add_module(client, project["project_id"], name="billing", title="  Billing team ")

    assert created["title"] == "Billing team"


def test_create_module_twice_reports_a_conflict(client, project):
    add_module(client, project["project_id"], name="core")

    response = client.post(f"/api/v1/projects/{project['project_id']}/modules", json={"name": "core"})

    assert response.status_code == 409
    assert "already exists" in response.json()["error_message"]


@pytest.mark.parametrize("name, status", [("", 400), ("   ", 400), ("Bad Name", 422), ("with/slash", 422)])
def test_create_module_with_an_unusable_name_is_refused(client, project, name, status):
    response = client.post(f"/api/v1/projects/{project['project_id']}/modules", json={"name": name})

    assert response.status_code == status


def test_create_module_in_a_missing_project_is_not_found(client):
    response = client.post("/api/v1/projects/ghost-project/modules", json={"name": "core"})

    assert response.status_code == 404


def test_module_routes_without_credentials_are_refused(api_client, project):
    guest_client = api_client()
    pid = project["project_id"]

    listed = guest_client.get("/api/v1/modules")
    groups = guest_client.get("/api/v1/modules/core/groups")
    documents = guest_client.get("/api/v1/modules/core/groups/some.group.0001/documents")
    predecessors = guest_client.get("/api/v1/documents/some.group.0001.0001-T/predecessors")
    created = guest_client.post(f"/api/v1/projects/{pid}/modules", json={"name": "core"})
    patched = guest_client.patch(f"/api/v1/projects/{pid}/modules/core", json={"title": "x"})
    archived = guest_client.post(f"/api/v1/projects/{pid}/modules/core/archive")
    restored = guest_client.post(f"/api/v1/projects/{pid}/modules/core/restore")
    deleted = guest_client.delete(f"/api/v1/projects/{pid}/modules/core")

    codes = [r.status_code for r in (listed, groups, documents, predecessors, created, patched, archived,
                                    restored, deleted)]
    assert codes == [401] * 9



def test_module_changes_are_refused_without_a_role_on_the_project(api_client, client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]
    add_module(client, pid, name="core")

    created = outsider_client.post(f"/api/v1/projects/{pid}/modules", json={"name": "sneaky"})
    patched = outsider_client.patch(f"/api/v1/projects/{pid}/modules/core", json={"title": "Hijacked"})
    archived = outsider_client.post(f"/api/v1/projects/{pid}/modules/core/archive")
    restored = outsider_client.post(f"/api/v1/projects/{pid}/modules/core/restore")
    deleted = outsider_client.delete(f"/api/v1/projects/{pid}/modules/core")

    assert [r.status_code for r in (created, patched, archived, restored, deleted)] == [403] * 5
    items = client.get("/api/v1/modules", params={"project_id": pid}).json()["items"]
    assert [item["name"] for item in items] == ["none", "core"] and items[1]["title"] == "core"
