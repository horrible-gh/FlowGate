"""Project test commands: the registry of commands a project verifies with."""
import pytest


def add_command(client, project_id, command="pytest -q tests", description=""):
    response = client.post(f"/api/v1/projects/{project_id}/test-commands",
                           json={"command": command, "description": description})
    assert response.status_code == 201, response.text
    return response.json()


def listed(client, project_id):
    return client.get(f"/api/v1/projects/{project_id}/test-commands").json()["data"]


def test_create_test_command_normalizes_whitespace_and_marks_it_manual(client, project):
    created = add_command(client, project["project_id"], command="  pytest   -q \t tests ", description="Unit run")

    assert created["command"] == "pytest -q tests"
    assert created["origin"] == "manual" and created["description"] == "Unit run"
    assert created["project_id"] == project["project_id"]
    assert [row["id"] for row in listed(client, project["project_id"])] == [created["id"]]


def test_create_test_command_twice_reports_a_conflict(client, project):
    pid = project["project_id"]
    add_command(client, pid, command="pytest -q tests")

    response = client.post(f"/api/v1/projects/{pid}/test-commands", json={"command": "pytest   -q   tests"})

    assert response.status_code == 409
    assert len(listed(client, pid)) == 1


@pytest.mark.parametrize("command", [None, "", "   ", "x" * 100000])
def test_create_test_command_with_an_unusable_command_is_refused(client, project, command):
    response = client.post(f"/api/v1/projects/{project['project_id']}/test-commands", json={"command": command})

    assert response.status_code == 422


def test_patch_test_command_changes_command_and_description(client, project):
    pid = project["project_id"]
    created = add_command(client, pid)

    response = client.patch(f"/api/v1/projects/{pid}/test-commands/{created['id']}",
                            json={"command": "pytest -x", "description": "Stop on first failure"})

    assert response.status_code == 200
    assert response.json()["command"] == "pytest -x"
    assert response.json()["description"] == "Stop on first failure"


def test_patch_test_command_onto_another_command_reports_a_conflict(client, project):
    pid = project["project_id"]
    add_command(client, pid, command="make check")
    second = add_command(client, pid, command="make lint")

    response = client.patch(f"/api/v1/projects/{pid}/test-commands/{second['id']}", json={"command": "make check"})

    assert response.status_code == 409


def test_patch_test_command_with_an_empty_command_is_refused(client, project):
    pid = project["project_id"]
    created = add_command(client, pid)

    response = client.patch(f"/api/v1/projects/{pid}/test-commands/{created['id']}", json={"command": "  "})

    assert response.status_code == 422


def test_patch_test_command_of_a_missing_command_is_not_found(client, project):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/test-commands/987654",
                            json={"description": "Nope"})

    assert response.status_code == 404


def test_delete_test_command_suppresses_it_and_a_second_delete_is_not_found(client, project):
    pid = project["project_id"]
    created = add_command(client, pid)

    first = client.delete(f"/api/v1/projects/{pid}/test-commands/{created['id']}")
    second = client.delete(f"/api/v1/projects/{pid}/test-commands/{created['id']}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert listed(client, pid) == []


def test_deleted_test_command_is_revived_when_added_again(client, project):
    pid = project["project_id"]
    created = add_command(client, pid, command="make test")
    client.delete(f"/api/v1/projects/{pid}/test-commands/{created['id']}")

    revived = add_command(client, pid, command="make test", description="Back again")

    assert revived["id"] == created["id"] and revived["description"] == "Back again"
    assert [row["id"] for row in listed(client, pid)] == [created["id"]]


def test_patch_of_a_deleted_test_command_is_not_found(client, project):
    pid = project["project_id"]
    created = add_command(client, pid)
    client.delete(f"/api/v1/projects/{pid}/test-commands/{created['id']}")

    response = client.patch(f"/api/v1/projects/{pid}/test-commands/{created['id']}", json={"description": "Late"})

    assert response.status_code == 404


def test_test_commands_are_refused_without_a_role_on_the_project(api_client, client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]
    created = add_command(client, pid)

    read = outsider_client.get(f"/api/v1/projects/{pid}/test-commands")
    add = outsider_client.post(f"/api/v1/projects/{pid}/test-commands", json={"command": "make x"})
    patched = outsider_client.patch(f"/api/v1/projects/{pid}/test-commands/{created['id']}", json={"description": "x"})
    deleted = outsider_client.delete(f"/api/v1/projects/{pid}/test-commands/{created['id']}")

    assert [read.status_code, add.status_code, patched.status_code, deleted.status_code] == [403] * 4
    assert [row["id"] for row in listed(client, pid)] == [created["id"]]
