"""Routes that read and control one run: detail, cancel, pause, card removal, run list, active state."""
import pytest

from flowgate.account.identity.users import admin as user_admin
from testkit import seed, wait
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def run_id(client, body, provider, provider_process, finished):
    """A run of ``document`` that has finished."""
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    finished(started.json()["run_id"])
    return started.json()["run_id"]


@pytest.fixture
def worker(project):
    """A project member who may run AI but did not start the run."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


def test_run_detail_shows_the_finished_run(client, run_id, document, provider):
    response = client.get(f"/api/v1/ai-invoke/{run_id}")

    assert response.status_code == 200
    detail = response.json()
    assert detail["run_id"] == run_id and detail["status"] == "finished"
    assert detail["doc_ref"] == document["doc_id"] and detail["doc_title"] == "Billing plan"
    assert detail["project_id"] == document["project_id"] and detail["provider_id"] == provider["id"]


def test_run_detail_refuses_outsiders_and_unknown_runs(api_client, client, run_id, outsider, viewer):
    assert api_client().get(f"/api/v1/ai-invoke/{run_id}").status_code == 401
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/{run_id}")
    assert refused.status_code == 403
    assert api_client(viewer).get(f"/api/v1/ai-invoke/{run_id}").status_code == 200
    unknown = client.get("/api/v1/ai-invoke/run-does-not-exist")
    assert unknown.status_code == 404


def test_cancel_refuses_a_reader_and_an_unknown_run(api_client, client, run_id, viewer):
    refused = api_client(viewer).post(f"/api/v1/ai-invoke/{run_id}/cancel")
    unknown = client.post("/api/v1/ai-invoke/run-does-not-exist/cancel")

    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert unknown.status_code == 404
    assert api_client().post(f"/api/v1/ai-invoke/{run_id}/cancel").status_code == 401


def test_pause_of_a_single_run_is_refused(client, body, provider, provider_process):
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.post(f"/api/v1/ai-invoke/{run_id}/pause")

    assert response.status_code == 422 and response.json()["code"] == "pause_not_supported"


def test_pause_refuses_a_reader_and_an_unknown_run(api_client, client, run_id, viewer):
    refused = api_client(viewer).post(f"/api/v1/ai-invoke/{run_id}/pause")
    unknown = client.post("/api/v1/ai-invoke/run-does-not-exist/pause")

    assert refused.status_code == 403 and refused.json()["code"] == "permission_denied"
    assert unknown.status_code == 404


def test_card_removal_of_a_run_without_a_card_is_idempotent(client, run_id, flow):
    response = client.delete(f"/api/v1/ai-invoke/runs/{run_id}/card")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "run_id": run_id, "group_id": flow["group_id"],
                               "dismissed": False, "already_dismissed": True}


def test_card_removal_of_a_finished_review_loop_removes_it_once(client, run_id, flow):
    invoke_seed.finished_review_loop(client.get(f"/api/v1/ai-invoke/{run_id}").json())
    before = client.get("/api/v1/ai-invoke/active-all").json()["runs"]

    first = client.delete(f"/api/v1/ai-invoke/runs/{run_id}/card")
    again = client.delete(f"/api/v1/ai-invoke/runs/{run_id}/card")

    assert run_id in [run["run_id"] for run in before]
    assert first.status_code == 200
    assert first.json() == {"ok": True, "run_id": run_id, "group_id": flow["group_id"],
                            "dismissed": True, "already_dismissed": False}
    assert again.status_code == 200
    assert again.json()["dismissed"] is False and again.json()["already_dismissed"] is True
    assert run_id not in [run["run_id"] for run in client.get("/api/v1/ai-invoke/active-all").json()["runs"]]
    assert client.get(f"/api/v1/ai-invoke/{run_id}").json()["status"] == "finished"


def test_card_removal_is_refused_to_others_and_for_unknown_runs(api_client, client, run_id, worker, viewer):
    other = api_client(worker).delete(f"/api/v1/ai-invoke/runs/{run_id}/card")
    reader = api_client(viewer).delete(f"/api/v1/ai-invoke/runs/{run_id}/card")
    unknown = client.delete("/api/v1/ai-invoke/runs/run-does-not-exist/card")

    assert other.status_code == 403 and other.json()["code"] == "run_card_forbidden"
    assert reader.status_code == 403 and reader.json()["code"] == "permission_denied"
    assert unknown.status_code == 404


def test_card_removal_of_a_live_run_finds_no_stored_run(client, body, provider, provider_process):
    provider_process.runs_until_cancelled()
    live = client.post(START, json=body())
    assert live.status_code == 200, live.json()
    run_id = live.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.delete(f"/api/v1/ai-invoke/runs/{run_id}/card")

    assert response.status_code == 404 and response.json()["code"] == "run_not_found"
    assert client.get(f"/api/v1/ai-invoke/{run_id}").json()["status"] == "running"


def test_run_list_by_flow_and_by_project_show_the_run(client, run_id, flow, project):
    by_flow = client.get(f"/api/v1/ai-invoke/runs?group_id={flow['group_id']}")
    by_project = client.get(f"/api/v1/ai-invoke/runs?project={project['project_id']}")

    assert by_flow.status_code == 200 and by_project.status_code == 200
    assert [item["run_id"] for item in by_flow.json()["items"]] == [run_id]
    assert by_flow.json()["total"] == 1 and by_flow.json()["has_more"] is False
    assert run_id in [item["run_id"] for item in by_project.json()["items"]]


def test_run_list_by_document_pages_with_a_cursor(client, body, flow, document, provider, provider_process, finished):
    run_ids = []
    for _ in range(2):
        started = client.post(START, json=body())
        run_ids.append(finished(started.json()["run_id"])["run_id"])

    first = client.get(f"/api/v1/ai-invoke/runs?group_id={flow['group_id']}&doc_ref={document['doc_id']}&limit=1")
    assert first.status_code == 200 and first.json()["has_more"] is True
    cursor = first.json()["next_cursor"]
    second = client.get(f"/api/v1/ai-invoke/runs?group_id={flow['group_id']}&doc_ref={document['doc_id']}"
                        f"&limit=1&cursor={cursor}")

    assert second.status_code == 200
    seen = [first.json()["items"][0]["run_id"], second.json()["items"][0]["run_id"]]
    assert sorted(seen) == sorted(run_ids)


def test_run_list_without_a_scope_is_refused(client):
    response = client.get("/api/v1/ai-invoke/runs")

    assert response.status_code == 422 and response.json()["code"] == "validation_failed"
    assert response.json()["errors"][0]["loc"] == "group_id"


@pytest.mark.parametrize("query", ["?group_id=a.b.c&project=a", "?group_id=bad", "?project=Bad Project"])
def test_run_list_naming_no_real_flow_or_project_is_not_found(client, query):
    response = client.get(f"/api/v1/ai-invoke/runs{query}")

    assert response.status_code == 404


def test_run_list_refuses_outsiders_and_unknown_projects(api_client, client, flow, outsider):
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/runs?group_id={flow['group_id']}")
    unknown = client.get("/api/v1/ai-invoke/runs?project=nosuchproject")

    assert refused.status_code == 403
    assert unknown.status_code == 404


def test_active_state_follows_the_live_run(client, body, flow, provider, provider_process, finished):
    idle = client.get(f"/api/v1/ai-invoke/active?group_id={flow['group_id']}")
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    busy = client.get(f"/api/v1/ai-invoke/active?group_id={flow['group_id']}")

    assert idle.status_code == 200 and idle.json()["active"] is False
    assert busy.status_code == 200 and busy.json()["active"] is True and busy.json()["run_id"] == run_id
    assert busy.json()["mutation_locked"] is True
    client.post(f"/api/v1/ai-invoke/{run_id}/cancel")
    finished(run_id)
    after = client.get(f"/api/v1/ai-invoke/active?group_id={flow['group_id']}&conflict_progress=true")
    assert after.status_code == 200 and after.json()["active"] is False
    assert after.json()["conflict_progress"] is None


def test_active_state_refuses_bad_ids_outsiders_and_unknown_projects(api_client, client, flow, outsider):
    bad = client.get("/api/v1/ai-invoke/active?group_id=bad")
    refused = api_client(outsider).get(f"/api/v1/ai-invoke/active?group_id={flow['group_id']}")
    unknown = client.get("/api/v1/ai-invoke/active?group_id=nosuchproject.none.0001")

    assert bad.status_code == 404
    assert refused.status_code == 403
    assert unknown.status_code == 404


def test_active_all_names_the_project_and_flow_of_each_item(client, body, flow, project, admin_user, provider,
                                                            provider_process):
    paused_flow = seed.flows.create_flow(project)
    invoke_seed.pause_chain(seed.documents.create_document(paused_flow, admin_user, type_code="N"), admin_user)
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    wait.until(lambda: provider_process.calls, timeout=10)

    active = client.get("/api/v1/ai-invoke/active-all").json()

    def names(items):
        return [(item["group_id"], item["project_id"], item["project_name"], item["flow_title"]) for item in items]

    assert names(active["runs"]) == [
        (flow["group_id"], project["project_id"], project["project_name"], flow["title"])]
    assert names(active["paused"]) == [
        (paused_flow["group_id"], project["project_id"], project["project_name"], paused_flow["title"])]


def test_active_all_keeps_an_item_of_a_lost_project_without_its_names(api_client, document, project, worker):
    invoke_seed.pause_chain(document, worker)
    user_admin.revoke_project_role(worker["user_id"], project["project_id"])

    response = api_client(worker).get("/api/v1/ai-invoke/active-all")

    assert response.status_code == 200
    assert [(item["group_id"], item["project_name"], item["flow_title"]) for item in response.json()["paused"]] == [
        (document["group_id"], None, None)]


def test_active_all_names_the_project_of_a_run_without_a_flow(api_client, project, worker, project_run):
    run_id = project_run(worker)
    caller = api_client(worker)

    def names():
        return [(item["run_id"], item["project_id"], item["project_name"], item["flow_title"])
                for item in caller.get("/api/v1/ai-invoke/active-all").json()["runs"]]

    assert names() == [(run_id, project["project_id"], project["project_name"], None)]
    user_admin.revoke_project_role(worker["user_id"], project["project_id"])
    assert names() == [(run_id, project["project_id"], None, None)]


def test_active_all_lists_only_the_callers_live_runs(api_client, client, body, provider, provider_process, worker):
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    mine = client.get("/api/v1/ai-invoke/active-all")
    theirs = api_client(worker).get("/api/v1/ai-invoke/active-all")

    assert mine.status_code == 200 and [run["run_id"] for run in mine.json()["runs"]] == [run_id]
    assert theirs.status_code == 200 and theirs.json()["runs"] == [] and theirs.json()["paused"] == []
    assert api_client().get("/api/v1/ai-invoke/active-all").status_code == 401


def test_rework_hint_names_the_previous_timeout(client, body, flow, document, provider, provider_process, finished):
    path = f"/api/v1/ai-invoke/rework-hint?group_id={flow['group_id']}&doc_ref={document['doc_id']}"
    before = client.get(path)
    provider_process.times_out()
    finished(client.post(START, json=body(action_scope="rework")).json()["run_id"])

    after = client.get(path)

    assert before.status_code == 200 and before.json() == {"ok": True, "timeout_kind": None}
    assert after.status_code == 200 and after.json() == {"ok": True, "timeout_kind": "no_progress"}


def test_rework_hint_refuses_bad_ids_and_outsiders(api_client, client, flow, document, outsider):
    bad = client.get("/api/v1/ai-invoke/rework-hint?group_id=bad&doc_ref=bad")
    refused = api_client(outsider).get(
        f"/api/v1/ai-invoke/rework-hint?group_id={flow['group_id']}&doc_ref={document['doc_id']}")

    assert bad.status_code == 404
    assert refused.status_code == 403
