"""System > General storage root: what is saved, what is in force and where it comes from."""
from pathlib import Path

import pytest

from testkit import seed


def save_root(client, value):
    return client.patch("/api/v1/system/settings", json={"updates": {"storage_root": value}})


def test_the_environment_root_wins_and_is_reported_as_the_source(client, storage_root):
    response = client.get("/api/v1/system/settings/storage-root")

    body = response.json()
    assert response.status_code == 200
    assert (body["project_id"], body["effective"], body["source"]) == (None, str(storage_root), "environment")
    assert body["overrides"] == {"environment": True, "project": False}
    described = client.get("/api/v1/system/storage-root")
    assert described.status_code == 200
    assert (described.json()["effective_value"], described.json()["effective_source"]) == (str(storage_root), "env")
    assert described.json()["env_override"] is True


def test_the_saved_system_root_is_in_force_without_an_environment_root(client, no_storage_env, tmp_path):
    root = str(tmp_path / "sysroot")
    assert save_root(client, root).status_code == 200

    body = client.get("/api/v1/system/settings/storage-root").json()
    assert body["configured"] == {"system": root, "project": None}
    assert (body["effective"], body["source"]) == (root, "system")
    assert body["overrides"] == {"environment": False, "project": False}
    described = client.get("/api/v1/system/storage-root")
    assert described.status_code == 200
    assert described.json() == {"project_id": None, "configured_value": root, "project_override": None,
                                "effective_value": root, "effective_source": "system_setting", "env_override": False}
    assert {row["setting_key"]: row for row in client.get("/api/v1/system/settings").json()["settings"]}[
        "storage_root"]["setting_value"] == root


def test_the_environment_root_shadows_the_saved_one_which_is_still_reported(client, storage_root, tmp_path):
    root = str(tmp_path / "sysroot")
    save_root(client, root)

    body = client.get("/api/v1/system/settings/storage-root").json()
    assert body["configured"]["system"] == root
    assert (body["effective"], body["source"]) == (str(storage_root), "environment")
    described = client.get("/api/v1/system/storage-root").json()
    assert (described["configured_value"], described["effective_value"]) == (root, str(storage_root))
    assert (described["effective_source"], described["env_override"]) == ("env", True)


@pytest.mark.parametrize("saved", [None, "", "   "])
def test_the_default_root_applies_when_nothing_usable_is_saved(client, no_storage_env, saved):
    if saved is not None:
        save_root(client, saved)

    response = client.get("/api/v1/system/settings/storage-root")

    body = response.json()
    assert response.status_code == 200
    assert body["configured"] == {"system": None, "project": None}
    assert (body["effective"], body["source"]) == (str(Path.cwd() / "storage"), "default")
    assert body["overrides"] == {"environment": False, "project": False}
    described = client.get("/api/v1/system/storage-root").json()
    assert described["configured_value"] is None and described["effective_source"] == "default"
    assert described["effective_value"] == str(Path.cwd() / "storage")


def test_a_project_without_an_override_follows_the_system_root(client, project, no_storage_env, tmp_path):
    root = str(tmp_path / "sysroot")
    save_root(client, root)

    response = client.get("/api/v1/system/settings/storage-root", params={"project_id": project["project_id"]})

    body = response.json()
    assert response.status_code == 200 and body["project_id"] == project["project_id"]
    assert body["configured"] == {"system": root, "project": None}
    assert (body["effective"], body["source"]) == (root, "system") and body["overrides"]["project"] is False


def test_an_unknown_project_is_not_found(client, no_storage_env):
    response = client.get("/api/v1/system/settings/storage-root", params={"project_id": "no-such-project"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_read_the_storage_root(api_client, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))

    assert outsider.get("/api/v1/system/settings/storage-root").status_code == 403
    assert outsider.get("/api/v1/system/storage-root").status_code == 403


def test_the_storage_root_requires_signing_in(anon_client, api_client):
    garbage = api_client(token="not-a-token")

    assert anon_client.get("/api/v1/system/settings/storage-root").status_code == 401
    assert anon_client.get("/api/v1/system/storage-root").status_code == 401
    assert garbage.get("/api/v1/system/storage-root").status_code == 401
