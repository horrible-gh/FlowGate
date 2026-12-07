"""System Agent registry routes: create, list, read and change the Agents every project shares."""
import pytest

from testkit.seed import ai_agents as agent_seed


def test_create_makes_an_enabled_remote_agent_with_the_default_policy(client):
    response = client.post("/api/v1/system/agents", json={"name": "Build box"})

    assert response.status_code == 201
    body = response.json()
    assert response.headers["Location"] == f"/flowgate/api/v1/system/agents/{body['agent_id']}"
    assert response.headers["Cache-Control"] == "no-store"
    assert (body["scope"], body["name"], body["enabled"], body["location"], body["connection_mode"]) == (
        "system", "Build box", True, "remote", "agent_pull")
    assert (body["max_concurrent_jobs"], body["workspace_cleanup_enabled"],
            body["workspace_cleanup_retention_hours"]) == (4, True, 24)
    assert (body["registration_status"], body["credential_status"], body["online_status"]) == (
        "unregistered", "none", "offline")


def test_create_keeps_the_given_policy_and_trims_the_name_and_working_directory(client):
    response = client.post("/api/v1/system/agents", json={
        "name": "  Padded  ", "max_concurrent_jobs": 2, "remote_workdir": "  /srv/work  ",
        "workspace_cleanup_enabled": False, "workspace_cleanup_retention_hours": 720})

    body = response.json()
    assert response.status_code == 201
    assert (body["name"], body["max_concurrent_jobs"], body["remote_workdir"]) == ("Padded", 2, "/srv/work")
    assert (body["workspace_cleanup_enabled"], body["workspace_cleanup_retention_hours"]) == (False, 720)


@pytest.mark.parametrize("body", [
    {},
    {"name": ""},
    {"name": "   "},
    {"name": "x" * 101},
    {"name": "a", "max_concurrent_jobs": 0},
    {"name": "a", "max_concurrent_jobs": 33},
    {"name": "a", "max_concurrent_jobs": True},
    {"name": "a", "workspace_cleanup_enabled": "yes"},
    {"name": "a", "workspace_cleanup_retention_hours": 0},
    {"name": "a", "workspace_cleanup_retention_hours": 721},
    {"name": "a", "location": "local"},
    {"name": "a", "owner_user_id": "usr_other"},
])
def test_create_with_an_invalid_body_is_refused_with_the_agent_error_shape(client, body):
    response = client.post("/api/v1/system/agents", json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert (response.json()["ok"], error["code"], error["message"]) == (False, "validation_failed", "Invalid Agent field")


def test_list_holds_every_system_agent_and_no_personal_one(client, admin_user):
    first, second = agent_seed.create(name="First"), agent_seed.create(name="Second")
    mine = agent_seed.create(owner=admin_user["user_id"], name="Mine")

    response = client.get("/api/v1/system/agents")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    listed = {row["agent_id"] for row in response.json()["agents"]}
    assert {first["agent_id"], second["agent_id"]} <= listed
    assert mine["agent_id"] not in listed


def test_get_returns_the_agent_detail(client):
    created = agent_seed.create(name="Detail", remote_workdir="/srv/d")

    response = client.get(f"/api/v1/system/agents/{created['agent_id']}")

    body = response.json()
    assert response.status_code == 200
    assert (body["agent_id"], body["name"], body["remote_workdir"]) == (created["agent_id"], "Detail", "/srv/d")
    assert body["configured_capabilities"] == {"ai_cli": True, "ai_api": True, "storage": False}
    assert body["effective_capabilities"] == {"ai_cli": False, "ai_api": False, "storage": False}
    assert (body["running_jobs"], body["queued_jobs"]) == (0, 0)


def test_get_of_an_unknown_agent_is_not_found(client):
    response = client.get("/api/v1/system/agents/agt_missing")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"


def test_get_of_a_personal_agent_through_the_system_route_is_not_found(client, admin_user):
    mine = agent_seed.create(owner=admin_user["user_id"])

    response = client.get(f"/api/v1/system/agents/{mine['agent_id']}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"


def test_patch_changes_only_the_named_fields(client):
    created = agent_seed.create(name="Old", remote_workdir="/srv/keep")

    response = client.patch(f"/api/v1/system/agents/{created['agent_id']}",
                            json={"name": " New ", "enabled": False, "max_concurrent_jobs": 8})

    body = response.json()
    assert response.status_code == 200
    assert (body["name"], body["enabled"], body["max_concurrent_jobs"]) == ("New", False, 8)
    assert (body["remote_workdir"], body["workspace_cleanup_retention_hours"], body["location"]) == (
        "/srv/keep", 24, "remote")


@pytest.mark.parametrize("cleared", [None, "   "])
def test_patch_with_a_blank_working_directory_clears_it(client, cleared):
    created = agent_seed.create(remote_workdir="/srv/work")

    response = client.patch(f"/api/v1/system/agents/{created['agent_id']}", json={"remote_workdir": cleared})

    assert response.status_code == 200
    assert response.json()["remote_workdir"] is None


@pytest.mark.parametrize("body", [
    {"name": None},
    {"enabled": None},
    {"name": "  "},
    {"name": "x" * 101},
    {"max_concurrent_jobs": 0},
    {"max_concurrent_jobs": 33},
    {"max_concurrent_jobs": "4"},
    {"workspace_cleanup_retention_hours": 0},
    {"workspace_cleanup_retention_hours": 721},
    {"workspace_cleanup_enabled": "yes"},
    {"location": "local"},
    {"configured_capabilities": {"ai_cli": False, "ai_api": False, "storage": False}},
])
def test_patch_with_an_invalid_field_is_refused_and_changes_nothing(client, body):
    created = agent_seed.create(name="Keep")

    response = client.patch(f"/api/v1/system/agents/{created['agent_id']}", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"
    assert client.get(f"/api/v1/system/agents/{created['agent_id']}").json()["name"] == "Keep"


def test_patch_without_any_field_is_refused_as_required(client):
    created = agent_seed.create()

    response = client.patch(f"/api/v1/system/agents/{created['agent_id']}", json={})

    assert response.status_code == 422
    error = response.json()["error"]
    assert (error["code"], error["details"]) == ("validation_failed", {"field": "body", "reason": "required"})


def test_patch_of_an_unknown_agent_is_not_found(client):
    response = client.patch("/api/v1/system/agents/agt_missing", json={"name": "x"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"
