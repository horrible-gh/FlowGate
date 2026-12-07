"""A continuous run paused at a step boundary and resumed at its next step: pause and resume of a chain."""
import pytest

from testkit import wait
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def chain(client, body, flow, document, admin_user, provider, provider_process, finished):
    """A two-step chain of ``document`` whose starter paused it while step 1 was being done.

    Returns the paused run's id, the pause answer and the run's detail once it ended.
    """
    invoke_seed.decide_sequence(document, steps=2)
    provider_process.pauses_at_boundary(work=lambda run: invoke_seed.complete_step(flow, admin_user, document, 1))
    started = client.post(START, json=body(mode="continuous", continuation_target_seq=2))
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    pause = client.post(f"/api/v1/ai-invoke/{run_id}/pause")
    return {"run_id": run_id, "pause": pause, "detail": finished(run_id)}


def test_pause_of_a_continuous_run_ends_it_at_the_step_boundary_and_keeps_its_card(client, chain, flow):
    assert chain["pause"].status_code == 200
    assert chain["pause"].json() == {"ok": True, "run_id": chain["run_id"], "group_id": flow["group_id"],
                                     "status": "pause_requested", "effective_at": "step_boundary"}
    assert chain["detail"]["mode"] == "continuous" and chain["detail"]["end_reason"] == "user_paused"
    paused = client.get("/api/v1/ai-invoke/active-all").json()["paused"]
    assert [(row["group_id"], row["stop_kind"], row["stop_run_id"], row["resume_available"]) for row in paused] == [
        (flow["group_id"], "user", chain["run_id"], True)]


def test_pause_of_a_finished_continuous_run_is_refused(client, chain):
    response = client.post(f"/api/v1/ai-invoke/{chain['run_id']}/pause")

    assert response.status_code == 409 and response.json()["code"] == "run_already_finished"


def test_resume_of_a_paused_chain_runs_its_next_step(client, chain, flow, provider_process):
    provider_process.runs_until_cancelled()

    response = client.post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 200, response.json()
    resumed = response.json()["run_id"]
    wait.until(lambda: len(provider_process.calls) == 2, timeout=10)
    detail = client.get(f"/api/v1/ai-invoke/{resumed}").json()
    assert resumed != chain["run_id"]
    assert detail["mode"] == "continuous" and detail["hop_item_seq"] == 2
    assert client.get("/api/v1/ai-invoke/active-all").json()["paused"] == []


def test_resume_with_no_step_left_to_work_is_refused_and_keeps_the_pause(client, flow, document, admin_user,
                                                                         provider, provider_process):
    invoke_seed.decide_sequence(document, steps=2)
    invoke_seed.complete_step(flow, admin_user, document, 1)
    invoke_seed.complete_step(flow, admin_user, document, 2, approved=False)
    invoke_seed.pause_chain(document, admin_user, target_seq=2)

    response = client.post("/api/v1/ai-invoke/resume", json={"group_id": flow["group_id"]})

    assert response.status_code == 422 and response.json()["code"] == "no_pending_worker_steps"
    assert provider_process.calls == []
    paused = client.get("/api/v1/ai-invoke/active-all").json()["paused"]
    assert [(row["group_id"], row["resume_block_code"]) for row in paused] == [
        (flow["group_id"], "no_pending_worker_steps")]
