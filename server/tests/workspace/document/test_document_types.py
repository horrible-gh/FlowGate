"""Document type routes: the catalogue and a project's own extension types."""
import pytest


@pytest.fixture
def project_id(flow):
    return flow["project_id"]


def new_type(project_id, code="ZZ", **extra):
    return {"project_id": project_id, "type_code": code, "type_name": "Custom", "series": "general", **extra}


def type_row(client, project_id, code):
    rows = client.get("/api/v1/documents/types/list", params={"project_id": project_id}).json()
    return next((row for row in rows if row["type_code"] == code and row["project_id"] == project_id), None)


# ── GET /documents/types/list ───────────────────────────────────────────────

def test_type_list_returns_the_system_types_and_filters_by_series(client, project_id):
    everything = client.get("/api/v1/documents/types/list", params={"project_id": project_id})
    series = everything.json()[0]["series"]

    filtered = client.get("/api/v1/documents/types/list", params={"project_id": project_id, "series": series})

    assert everything.status_code == filtered.status_code == 200
    assert any(row["is_system"] for row in everything.json())
    assert filtered.json() and {row["series"] for row in filtered.json()} == {series}


def test_type_list_of_an_unknown_series_is_empty(client, project_id):
    response = client.get("/api/v1/documents/types/list", params={"project_id": project_id, "series": "nothing"})

    assert response.status_code == 200 and response.json() == []


def test_type_list_without_credentials_is_refused(api_client, project_id):
    assert api_client().get("/api/v1/documents/types/list", params={"project_id": project_id}).status_code == 401


def test_type_list_without_project_membership_is_refused(api_client, outsider, project_id):
    response = api_client(outsider).get("/api/v1/documents/types/list", params={"project_id": project_id})

    assert response.status_code == 403


# ── POST /documents/types ───────────────────────────────────────────────────

def test_create_type_adds_a_non_system_type_to_the_project(client, project_id):
    response = client.post("/api/v1/documents/types", json=new_type(project_id, sort_order=3))

    assert response.status_code == 201
    assert response.json()["type_code"] == "ZZ" and not response.json()["is_system"]
    assert type_row(client, project_id, "ZZ") is not None


def test_create_type_that_exists_is_a_conflict(client, project_id):
    assert client.post("/api/v1/documents/types", json=new_type(project_id)).status_code == 201

    response = client.post("/api/v1/documents/types", json=new_type(project_id))

    assert response.status_code == 409 and "already exists" in response.json()["detail"]


@pytest.mark.parametrize("change", [{"series": "unknown"}, {"type_code": None}, {"project_id": None}])
def test_create_type_with_invalid_input_is_refused(client, project_id, change):
    payload = {**new_type(project_id), **change}

    assert client.post("/api/v1/documents/types", json=payload).status_code == 422


def test_create_type_without_credentials_is_refused(api_client, project_id):
    assert api_client().post("/api/v1/documents/types", json=new_type(project_id)).status_code == 401


def test_create_type_without_project_permission_is_refused(api_client, outsider, project_id):
    assert api_client(outsider).post("/api/v1/documents/types", json=new_type(project_id)).status_code == 403


# ── DELETE /documents/types/{type_id} ───────────────────────────────────────

def test_delete_type_removes_a_project_type(client, project_id):
    created = client.post("/api/v1/documents/types", json=new_type(project_id)).json()

    response = client.delete(f"/api/v1/documents/types/{created['id']}")

    assert response.status_code == 204 and type_row(client, project_id, "ZZ") is None


def test_delete_of_a_system_type_is_forbidden_and_keeps_it(client, project_id):
    system = next(row for row in client.get("/api/v1/documents/types/list").json() if row["is_system"])

    response = client.delete(f"/api/v1/documents/types/{system['id']}")

    assert response.status_code == 403 and "cannot be deleted" in response.json()["detail"]
    assert any(row["id"] == system["id"] for row in client.get("/api/v1/documents/types/list").json())


def test_delete_type_with_a_non_numeric_id_is_refused(client):
    assert client.delete("/api/v1/documents/types/abc").status_code == 422


def test_delete_type_without_credentials_is_refused(api_client):
    assert api_client().delete("/api/v1/documents/types/1").status_code == 401


def test_delete_type_without_project_permission_is_refused(api_client, outsider, client, project_id):
    created = client.post("/api/v1/documents/types", json=new_type(project_id)).json()

    assert api_client(outsider).delete(f"/api/v1/documents/types/{created['id']}").status_code == 403
