"""Document type management of a project."""
import pytest


def create_type(client, project_id, code="ZZ", **fields):
    response = client.post(f"/api/v1/projects/{project_id}/document-types",
                           json={"code": code, "label": "Zed report", "category": "general", **fields})
    assert response.status_code == 201, response.text
    return response.json()


def test_document_types_list_carries_the_work_plan_registry(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/document-types")

    assert response.status_code == 200
    body = response.json()
    assert body["data"] and body["work_plan_countable_types"]
    assert {"id", "code", "label", "category", "is_system"} <= set(body["data"][0])


def test_create_document_type_accepts_the_client_field_names(client, project):
    created = create_type(client, project["project_id"], code="ZZ", color="#ff0000")

    assert created["type_code"] == "ZZ"
    listed = client.get(f"/api/v1/projects/{project['project_id']}/document-types").json()["data"]
    assert "ZZ" in [row["code"] for row in listed]


def test_create_document_type_accepts_the_legacy_field_names(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/document-types",
                           json={"type_code": "ZY", "type_name": "Legacy shape", "series": "general"})

    assert response.status_code == 201


@pytest.mark.parametrize("payload", [
    {"label": "No code", "category": "general"},
    {"code": "ZX", "label": "No series"},
])
def test_create_document_type_without_code_or_series_is_refused(client, project, payload):
    response = client.post(f"/api/v1/projects/{project['project_id']}/document-types", json=payload)

    assert response.status_code == 422


def test_patch_document_type_changes_label_and_activation(client, project):
    pid = project["project_id"]
    created = create_type(client, pid)
    type_id = created["id"]

    response = client.patch(f"/api/v1/projects/{pid}/document-types/{type_id}",
                            json={"label": "Renamed", "is_active": 0})

    assert response.status_code == 200
    row = next(row for row in client.get(f"/api/v1/projects/{pid}/document-types").json()["data"]
               if row["id"] == type_id)
    assert row["label"] == "Renamed" and not row["is_active"]


def test_patch_document_type_of_a_missing_type_is_not_found(client, project):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/document-types/987654", json={"label": "Nope"})

    assert response.status_code == 404


@pytest.mark.parametrize("payload", [{"is_active": "maybe"}, {"sort_order": "first"}, {"label": ["a"]}])
def test_patch_document_type_with_an_invalid_body_is_refused_and_changes_nothing(client, project, payload):
    pid = project["project_id"]
    type_id = create_type(client, pid)["id"]

    response = client.patch(f"/api/v1/projects/{pid}/document-types/{type_id}", json=payload)

    assert response.status_code == 422
    row = next(row for row in client.get(f"/api/v1/projects/{pid}/document-types").json()["data"] if row["id"] == type_id)
    assert row["label"] == "Zed report" and row["is_active"]


def test_patch_document_type_with_a_non_numeric_id_is_refused(client, project):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/document-types/abc", json={"label": "Nope"})

    assert response.status_code == 422


def test_delete_document_type_removes_it_from_the_list(client, project):
    pid = project["project_id"]
    type_id = create_type(client, pid)["id"]

    response = client.delete(f"/api/v1/projects/{pid}/document-types/{type_id}")

    assert response.status_code == 200 and response.json() == {"detail": "deleted"}
    listed = client.get(f"/api/v1/projects/{pid}/document-types").json()["data"]
    assert type_id not in [row["id"] for row in listed]


def test_delete_document_type_of_a_missing_type_is_not_found(client, project):
    response = client.delete(f"/api/v1/projects/{project['project_id']}/document-types/987654")

    assert response.status_code == 404


def test_delete_system_document_type_is_refused(client, project):
    pid = project["project_id"]
    system = [row for row in client.get(f"/api/v1/projects/{pid}/document-types").json()["data"] if row["is_system"]]
    assert system

    response = client.delete(f"/api/v1/projects/{pid}/document-types/{system[0]['id']}")

    assert response.status_code == 422
    assert "System-reserved" in response.text


def test_document_types_are_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    listed = outsider_client.get(f"/api/v1/projects/{pid}/document-types")
    created = outsider_client.post(f"/api/v1/projects/{pid}/document-types", json={"code": "ZW", "category": "general"})
    patched = outsider_client.patch(f"/api/v1/projects/{pid}/document-types/1", json={"label": "x"})
    deleted = outsider_client.delete(f"/api/v1/projects/{pid}/document-types/1")

    assert [listed.status_code, created.status_code, patched.status_code, deleted.status_code] == [403] * 4
