"""The system PATH directories FlowGate adds to a run's environment (administrators only)."""
import pytest


def add_path(client, directory):
    response = client.post("/api/v1/system-paths", json={"dir": str(directory)})
    assert response.status_code == 201, response.text
    return response.json()


def test_create_system_path_reports_the_position_and_whether_the_directory_exists(client, tmp_path):
    existing = tmp_path / "tools"
    existing.mkdir()

    created = add_path(client, existing)
    missing = add_path(client, tmp_path / "not-created")

    assert created["dir"] == str(existing) and created["exists"] is True and created["position"] == 0
    assert missing["exists"] is False and missing["position"] == 1


def test_list_system_paths_returns_them_in_order_with_the_server_path(client, tmp_path):
    first = add_path(client, tmp_path / "first")
    second = add_path(client, tmp_path / "second")

    response = client.get("/api/v1/system-paths")

    assert response.status_code == 200
    assert [row["path_id"] for row in response.json()["paths"]] == [first["path_id"], second["path_id"]]
    assert isinstance(response.json()["server_path"], list)


@pytest.mark.parametrize("directory", ["", "   ", "relative/dir", "a:b"])
def test_create_system_path_with_an_unusable_directory_is_refused(client, directory):
    response = client.post("/api/v1/system-paths", json={"dir": directory})

    assert response.status_code == 422
    assert "system_path_invalid" in response.text


def test_create_system_path_twice_reports_a_conflict(client, tmp_path):
    add_path(client, tmp_path / "once")

    response = client.post("/api/v1/system-paths", json={"dir": str(tmp_path / "once")})

    assert response.status_code == 409


def test_reorder_system_paths_applies_the_given_order(client, tmp_path):
    first = add_path(client, tmp_path / "first")
    second = add_path(client, tmp_path / "second")

    response = client.put("/api/v1/system-paths/order", json={"path_ids": [second["path_id"], first["path_id"]]})

    assert response.status_code == 200
    assert [row["path_id"] for row in response.json()["paths"]] == [second["path_id"], first["path_id"]]
    listed = client.get("/api/v1/system-paths").json()["paths"]
    assert [row["path_id"] for row in listed] == [second["path_id"], first["path_id"]]


def test_reorder_with_an_incomplete_id_list_is_refused(client, tmp_path):
    first = add_path(client, tmp_path / "first")
    add_path(client, tmp_path / "second")

    response = client.put("/api/v1/system-paths/order", json={"path_ids": [first["path_id"]]})

    assert response.status_code == 422
    assert "system_path_order_invalid" in response.text


def test_delete_system_path_removes_it_and_a_second_delete_is_not_found(client, tmp_path):
    created = add_path(client, tmp_path / "gone")

    first = client.delete(f"/api/v1/system-paths/{created['path_id']}")
    second = client.delete(f"/api/v1/system-paths/{created['path_id']}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert client.get("/api/v1/system-paths").json()["paths"] == []


def test_system_path_routes_are_for_administrators_only(api_client, client, outsider, tmp_path):
    outsider_client = api_client(outsider)
    created = add_path(client, tmp_path / "kept")

    listed = outsider_client.get("/api/v1/system-paths")
    add = outsider_client.post("/api/v1/system-paths", json={"dir": str(tmp_path / "sneaky")})
    order = outsider_client.put("/api/v1/system-paths/order", json={"path_ids": [created["path_id"]]})
    delete = outsider_client.delete(f"/api/v1/system-paths/{created['path_id']}")

    assert [r.status_code for r in (listed, add, order, delete)] == [403] * 4
    assert [row["path_id"] for row in client.get("/api/v1/system-paths").json()["paths"]] == [created["path_id"]]


def test_system_path_routes_without_credentials_are_refused(api_client):
    guest_client = api_client()

    response = guest_client.get("/api/v1/system-paths")

    assert response.status_code == 401
