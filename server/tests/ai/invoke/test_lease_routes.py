"""Group leases (inventory, manual release, history) and the project-level reads: providers and Flow activity.

Under pytest the lease store keeps its rows per test phase (``group_ai_leases._using_memory``), so a
lease is taken in the test body.
"""
import pytest

from testkit import seed, wait
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def worker(project):
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


def test_lease_inventory_lists_a_lease_left_behind(api_client, client, flow, project, admin_user, viewer):
    lease = invoke_seed.hold_lease(flow, admin_user)

    response = client.get(f"/api/v1/ai-invoke/leases?project={project['project_id']}")
    by_reader = api_client(viewer).get(f"/api/v1/ai-invoke/leases?project={project['project_id']}")

    assert response.status_code == 200 and by_reader.status_code == 200
    items = response.json()["items"]
    assert [(item["group_id"], item["run_id"], item["run_live"]) for item in items] == [
        (flow["group_id"], lease["run_id"], False)]
    assert items[0]["state"] == lease["state"]


def test_lease_inventory_refuses_bad_ids_outsiders_and_unknown_projects(api_client, client, project, outsider):
    bad = client.get("/api/v1/ai-invoke/leases?project=Bad Project")
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/leases?project={project['project_id']}")
    unknown = client.get("/api/v1/ai-invoke/leases?project=nosuchproject")

    assert bad.status_code == 404
    assert refused.status_code == 403
    assert unknown.status_code == 404


def test_manual_release_frees_a_lease_left_behind(client, body, flow, project, admin_user, provider, provider_process,
                                                  finished):
    lease = invoke_seed.hold_lease(flow, admin_user)

    response = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "group_id": flow["group_id"], "run_id": lease["run_id"], "released": True}
    assert client.get(f"/api/v1/ai-invoke/leases?project={project['project_id']}").json()["items"] == []
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    finished(started.json()["run_id"])


def test_manual_release_of_a_live_runs_lease_is_refused(client, body, flow, provider, provider_process):
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")

    assert response.status_code == 409 and response.json()["code"] == "run_still_live"
    assert response.json()["run_id"] == started.json()["run_id"]


def test_manual_release_without_a_lease_is_not_found(client, flow):
    response = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")

    assert response.status_code == 404 and response.json()["code"] == "lease_not_found"


def test_manual_release_refuses_bad_ids_readers_and_unknown_projects(api_client, client, flow, viewer):
    bad = client.post("/api/v1/ai-invoke/leases/bad/release")
    refused = api_client(viewer).post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    unknown = client.post("/api/v1/ai-invoke/leases/nosuchproject.none.0001/release")

    assert bad.status_code == 404
    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert unknown.status_code == 404


def test_lease_history_records_acquire_and_release(client, flow, admin_user):
    lease = invoke_seed.hold_lease(flow, admin_user)
    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    assert released.status_code == 200

    response = client.get(f"/api/v1/ai-invoke/lease-events?group_id={flow['group_id']}&run_id={lease['run_id']}")

    assert response.status_code == 200
    events = response.json()["items"]
    assert events and {event["run_id"] for event in events} == {lease["run_id"]}
    assert len({event["event_type"] for event in events}) >= 2


def test_lease_history_is_for_administrators_only(api_client, client, flow, worker):
    refused = api_client(worker).get(f"/api/v1/ai-invoke/lease-events?group_id={flow['group_id']}")
    bad = client.get("/api/v1/ai-invoke/lease-events?group_id=bad")

    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert bad.status_code == 404


def test_providers_lists_the_projects_runtime_providers(api_client, client, project, provider, viewer):
    response = client.get(f"/api/v1/ai-invoke/providers?project={project['project_id']}")
    by_reader = api_client(viewer).get(f"/api/v1/ai-invoke/providers?project={project['project_id']}")

    assert response.status_code == 200 and by_reader.status_code == 200
    briefs = {brief["id"]: brief for brief in response.json()["providers"]}
    assert provider["id"] in briefs
    assert briefs[provider["id"]]["owner"] == "system" and "accepts_images" in briefs[provider["id"]]
    assert "cli_command" not in briefs[provider["id"]]


def test_providers_refuses_bad_ids_outsiders_and_unknown_projects(api_client, client, project, outsider):
    bad = client.get("/api/v1/ai-invoke/providers?project=Bad Project")
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/providers?project={project['project_id']}")
    unknown = client.get("/api/v1/ai-invoke/providers?project=nosuchproject")

    assert bad.status_code == 404
    assert refused.status_code == 403
    assert unknown.status_code == 404


def test_flow_activity_counts_the_live_runs_of_each_flow(client, body, flow, project, provider, provider_process):
    idle = client.get(f"/api/v1/ai-invoke/flow-activity?project_id={project['project_id']}")
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    busy = client.get(f"/api/v1/ai-invoke/flow-activity?project_id={project['project_id']}")

    assert idle.status_code == 200 and idle.json() == {"ok": True, "runs": [], "flows": []}
    assert busy.status_code == 200
    assert busy.json()["flows"] == [{"group_id": flow["group_id"], "ai_runs": 1, "project_id": project["project_id"],
                                     "project_name": project["project_name"], "flow_title": flow["title"]}]
    assert busy.json()["runs"] == []


def test_flow_activity_without_a_project_covers_the_readable_projects_only(api_client, client, body, flow, project,
                                                                           provider, provider_process, viewer,
                                                                           outsider):
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    admin = client.get("/api/v1/ai-invoke/flow-activity")
    reader = api_client(viewer).get("/api/v1/ai-invoke/flow-activity")
    stranger = api_client(outsider).get("/api/v1/ai-invoke/flow-activity")

    named = {"group_id": flow["group_id"], "ai_runs": 1, "project_id": project["project_id"],
             "project_name": project["project_name"], "flow_title": flow["title"]}
    assert admin.status_code == 200 and named in admin.json()["flows"]
    assert reader.status_code == 200 and reader.json() == {"ok": True, "runs": [], "flows": [named]}
    assert stranger.status_code == 200 and stranger.json() == {"ok": True, "runs": [], "flows": []}
    assert api_client().get("/api/v1/ai-invoke/flow-activity").status_code == 401


def test_flow_activity_names_the_project_of_a_run_without_a_flow(api_client, project, admin_user, viewer, outsider,
                                                                 project_run):
    project_run(admin_user)
    key = f"{project['project_id']}.none.0000"
    named = {"group_id": key, "ai_runs": 1, "project_id": project["project_id"],
             "project_name": project["project_name"], "flow_title": key}

    of_project = api_client(viewer).get(f"/api/v1/ai-invoke/flow-activity?project_id={project['project_id']}")
    of_reader = api_client(viewer).get("/api/v1/ai-invoke/flow-activity")
    of_stranger = api_client(outsider).get("/api/v1/ai-invoke/flow-activity")

    assert of_project.json() == {"ok": True, "runs": [], "flows": [named]}
    assert of_reader.json() == {"ok": True, "runs": [], "flows": [named]}
    assert of_stranger.json() == {"ok": True, "runs": [], "flows": []}


def test_flow_activity_refuses_bad_ids_outsiders_and_unknown_projects(api_client, client, project, outsider):
    bad = client.get("/api/v1/ai-invoke/flow-activity?project_id=Bad Project")
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/flow-activity?project_id={project['project_id']}")
    unknown = client.get("/api/v1/ai-invoke/flow-activity?project_id=nosuchproject")

    assert bad.status_code == 404
    assert refused.status_code == 403
    assert unknown.status_code == 404
