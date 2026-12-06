"""Personal Agent routes: a signed-in user manages only the Agents they own."""
import pytest

from flowgate.account.identity.users import admin as user_admin
from flowgate.ai.agents.registry import AgentService
from testkit.seed import ai_agents as agent_seed


def test_create_makes_a_personal_agent_owned_by_the_caller(worker_client, worker):
    response = worker_client.post("/api/v1/me/agents", json={"name": "My laptop", "max_concurrent_jobs": 2})

    body = response.json()
    assert response.status_code == 201
    assert response.headers["Location"] == f"/flowgate/api/v1/me/agents/{body['agent_id']}"
    assert response.headers["Cache-Control"] == "no-store"
    assert (body["scope"], body["owner_user_id"], body["name"], body["max_concurrent_jobs"]) == (
        "personal", worker["user_id"], "My laptop", 2)
    assert (body["location"], body["connection_mode"]) == ("remote", "agent_pull")


@pytest.mark.parametrize("body", [
    {},
    {"name": "   "},
    {"name": "a", "max_concurrent_jobs": 0},
    {"name": "a", "owner_user_id": "usr_other"},
    {"name": "a", "location": "local"},
    {"name": "a", "configured_capabilities": {"ai_cli": True, "ai_api": True, "storage": True}},
])
def test_create_with_an_invalid_body_is_refused(worker_client, body):
    response = worker_client.post("/api/v1/me/agents", json=body)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


def test_list_holds_only_the_agents_of_the_caller(worker_client, worker, other_user):
    mine = agent_seed.create(owner=worker["user_id"])
    agent_seed.create(owner=other_user["user_id"])
    agent_seed.create()

    response = worker_client.get("/api/v1/me/agents")

    assert response.status_code == 200
    assert [row["agent_id"] for row in response.json()["agents"]] == [mine["agent_id"]]


def test_get_returns_an_own_agent_and_hides_another_users(worker_client, worker, other_user):
    mine = agent_seed.create(owner=worker["user_id"], name="Mine")
    theirs = agent_seed.create(owner=other_user["user_id"])

    own = worker_client.get(f"/api/v1/me/agents/{mine['agent_id']}")
    foreign = worker_client.get(f"/api/v1/me/agents/{theirs['agent_id']}")

    assert (own.status_code, own.json()["name"]) == (200, "Mine")
    assert foreign.status_code == 404 and foreign.json()["error"]["code"] == "agent_not_found"


def test_patch_changes_an_own_agent(worker_client, worker):
    mine = agent_seed.create(owner=worker["user_id"], name="Old")

    response = worker_client.patch(f"/api/v1/me/agents/{mine['agent_id']}", json={"name": "New", "enabled": False})

    assert response.status_code == 200
    assert (response.json()["name"], response.json()["enabled"]) == ("New", False)


def test_patch_without_a_field_is_refused_as_required(worker_client, worker):
    mine = agent_seed.create(owner=worker["user_id"])

    response = worker_client.patch(f"/api/v1/me/agents/{mine['agent_id']}", json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_issue_and_revoke_work_on_an_own_agent(worker_client, worker):
    mine = agent_seed.create(owner=worker["user_id"])

    issued = worker_client.post(f"/api/v1/me/agents/{mine['agent_id']}/enrollments", json={})
    credential = agent_seed.enroll(mine["agent_id"])
    revoked = worker_client.post(f"/api/v1/me/agents/{mine['agent_id']}/credential/revoke", json={})

    assert issued.status_code == 201 and issued.json()["enrollment_token"].startswith("enr_")
    assert credential.startswith("agc_")
    assert revoked.status_code == 200 and revoked.json()["credential_status"] == "revoked"


def test_delete_removes_an_own_agent(worker_client, worker):
    mine = agent_seed.create(owner=worker["user_id"])

    response = worker_client.delete(f"/api/v1/me/agents/{mine['agent_id']}")

    assert response.status_code == 204
    assert worker_client.get(f"/api/v1/me/agents/{mine['agent_id']}").status_code == 404
    assert worker_client.get("/api/v1/me/agents").json() == {"agents": []}


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/v1/me/agents/{aid}", None),
    ("PATCH", "/api/v1/me/agents/{aid}", {"name": "x"}),
    ("POST", "/api/v1/me/agents/{aid}/enrollments", {}),
    ("POST", "/api/v1/me/agents/{aid}/credential/revoke", {}),
    ("DELETE", "/api/v1/me/agents/{aid}", None),
])
def test_another_users_agent_is_not_found_on_every_route_and_stays_untouched(
        worker_client, other_user, method, path, body):
    theirs = agent_seed.create(owner=other_user["user_id"], name="Theirs")

    response = worker_client.request(method, path.format(aid=theirs["agent_id"]), json=body)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "agent_not_found"
    assert AgentService(owner_user_id=other_user["user_id"]).get(theirs["agent_id"])["name"] == "Theirs"


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/api/v1/me/agents", None),
    ("POST", "/api/v1/me/agents", {"name": "x"}),
    ("GET", "/api/v1/me/agents/agt_any", None),
    ("DELETE", "/api/v1/me/agents/agt_any", None),
])
def test_an_anonymous_request_is_refused(anonymous_client, method, path, body):
    response = anonymous_client.request(method, path, json=body)

    assert response.status_code == 401


def test_the_system_registry_does_not_show_or_reach_personal_agents(client, worker):
    mine = agent_seed.create(owner=worker["user_id"])

    listed = client.get("/api/v1/system/agents").json()["agents"]
    patched = client.patch(f"/api/v1/system/agents/{mine['agent_id']}", json={"name": "taken"})

    assert mine["agent_id"] not in [row["agent_id"] for row in listed]
    assert patched.status_code == 404


def test_a_deleted_personal_agent_neither_enrolls_nor_authenticates(
        worker_client, anonymous_client, api_client, personal, enroll_body, heartbeat_body, worker):
    pending = agent_seed.create(owner=worker["user_id"])
    token = agent_seed.issue(pending["agent_id"])
    worker_client.delete(f"/api/v1/me/agents/{pending['agent_id']}")
    worker_client.delete(f"/api/v1/me/agents/{personal['agent_id']}")

    enrolled = anonymous_client.post("/api/v1/agent/enrollments", json=enroll_body(token))
    machine_client = api_client(token=personal["credential"])
    beat = machine_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(personal["agent_id"]))

    assert enrolled.status_code == 409 and enrolled.json()["error"]["code"] == "enrollment_unavailable"
    assert beat.status_code == 401


def test_an_agent_whose_owner_was_deactivated_is_refused_on_its_next_call(
        personal_agent_client, personal, worker, heartbeat_body):
    user_admin.deactivate_user(worker["user_id"])

    response = personal_agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(personal["agent_id"]))

    assert response.status_code == 403
    assert response.json() == {"detail": "agent_owner_inactive"}
