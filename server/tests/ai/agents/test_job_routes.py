"""The machine job routes: an Agent claims a job, keeps its lease, starts it and reports the result."""
import pytest

from flowgate.ai.agents import jobs as agent_jobs
from testkit.seed import ai_agents as agent_seed


def lease_body(job, **fields):
    return {"lease_token": job["lease_token"], **fields}


def result_body(job, status="DONE", **fields):
    return {**agent_seed.terminal(status, **fields), "lease_token": job["lease_token"]}


# ââ claim ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_claim_with_nothing_queued_answers_no_content(agent_client):
    response = agent_client.post("/api/v1/agent/jobs/claim", json={})

    assert response.status_code == 204
    assert response.content == b"" and response.headers["Cache-Control"] == "no-store"


def test_claim_hands_the_queued_job_over_with_its_lease(agent, agent_client):
    queued = agent_seed.enqueue(agent["agent_id"], command_line="make test", stdin_text="in", cwd="w/1",
                                timeout_seconds=45)

    response = agent_client.post("/api/v1/agent/jobs/claim", json={})

    job = response.json()["job"]
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert (job["job_id"], job["attempt_id"]) == (queued["job_id"], queued["attempt_id"])
    assert (job["protocol_version"], job["execution_type"], job["command_line"], job["stdin_text"], job["cwd"],
            job["timeout_seconds"], job["cancel_requested"]) == (1, "remote_cli", "make test", "in", "w/1", 45, False)
    assert job["lease_token"].startswith("lsh_") and job["lease_expires_at"]


@pytest.mark.parametrize("token", [None, "agc_unknown", "not-a-credential"])
def test_claim_without_a_valid_credential_is_refused(api_client, token):
    machine_client = api_client(token=token)

    response = machine_client.post("/api/v1/agent/jobs/claim", json={})

    assert response.status_code == 401


def test_claim_with_a_body_field_is_refused(agent_client):
    response = agent_client.post("/api/v1/agent/jobs/claim", json={"max_jobs": 5})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_claim_by_an_agent_that_reported_no_ai_cli_is_refused(api_client):
    without_cli = agent_seed.registered(ai_cli=False)
    machine_client = api_client(token=without_cli["credential"])

    response = machine_client.post("/api/v1/agent/jobs/claim", json={})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "capability_required"


def test_claim_by_an_agent_on_an_unsupported_protocol_is_refused(agent, agent_client, heartbeat_body):
    agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"], protocol_version=2))

    response = agent_client.post("/api/v1/agent/jobs/claim", json={})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "agent_incompatible"


def test_claim_by_a_disabled_agent_is_refused(agent, agent_client, client):
    client.patch(f"/api/v1/system/agents/{agent['agent_id']}", json={"enabled": False})

    response = agent_client.post("/api/v1/agent/jobs/claim", json={})

    assert response.status_code == 403
    assert response.json() == {"detail": "agent_disabled"}


# ââ lease ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_lease_renewal_moves_the_expiry_forward(agent, agent_client, agent_job_clock):
    job = agent_seed.claimed(agent)
    agent_job_clock.advance(30)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/lease", json=lease_body(job))

    body = response.json()
    assert response.status_code == 200
    assert (body["job_id"], body["status"], body["renew_after_seconds"], body["cancel_requested"]) == (
        job["job_id"], "CLAIMED", 30, False)
    assert body["lease_expires_at"] > job["lease_expires_at"]


def test_lease_of_an_unknown_job_is_not_found(agent_client):
    response = agent_client.post("/api/v1/agent/jobs/job_missing/att_missing/lease", json={"lease_token": "lsh_x"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


def test_lease_with_the_wrong_token_is_refused(agent, agent_client):
    job = agent_seed.claimed(agent)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/lease",
                                 json={"lease_token": "lsh_wrong"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "lease_owner_mismatch"


@pytest.mark.parametrize("body", [{}, {"lease_token": ""}, {"lease_token": "lsh_x", "extra": 1}])
def test_lease_with_an_invalid_body_is_refused(agent_client, body):
    response = agent_client.post("/api/v1/agent/jobs/job_x/att_x/lease", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_lease_of_a_job_the_agent_may_not_run_is_refused(agent, personal_agent_client):
    job = agent_seed.claimed(agent)

    response = personal_agent_client.post(
        f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/lease", json=lease_body(job))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "agent_job_forbidden"


def test_lease_after_a_started_job_lost_its_lease_is_inactive(agent, agent_client, agent_job_clock):
    job = agent_seed.claimed(agent, start_it=True)
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/lease", json=lease_body(job))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "lease_inactive"


def test_lease_after_a_claimed_job_lost_its_lease_is_no_longer_the_agents(agent, agent_client, agent_job_clock):
    job = agent_seed.claimed(agent)
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/lease", json=lease_body(job))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "lease_owner_mismatch"


# ââ started ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_started_moves_the_job_to_started_and_a_repeat_is_idempotent(agent, agent_client):
    job = agent_seed.claimed(agent)

    first = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/started", json=lease_body(job))
    again = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/started", json=lease_body(job))

    assert first.status_code == 200 and again.status_code == 200
    assert (first.json()["status"], first.json()["idempotent"]) == ("STARTED", False)
    assert (again.json()["status"], again.json()["idempotent"]) == ("STARTED", True)
    assert again.json()["started_at"] == first.json()["started_at"]


def test_started_of_an_unknown_job_is_not_found(agent_client):
    response = agent_client.post("/api/v1/agent/jobs/job_missing/att_missing/started", json={"lease_token": "lsh_x"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


def test_started_with_the_wrong_token_is_refused(agent, agent_client):
    job = agent_seed.claimed(agent)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/started",
                                 json={"lease_token": "lsh_wrong"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "lease_owner_mismatch"


def test_started_after_the_job_ended_is_inactive(agent, agent_client):
    job = agent_seed.claimed(agent, start_it=True)
    agent_seed.report(agent["credential"], job, "DONE")

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/started", json=lease_body(job))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "lease_inactive"


def test_started_with_an_invalid_body_is_refused(agent_client):
    response = agent_client.post("/api/v1/agent/jobs/job_x/att_x/started", json={})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


# ââ report âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_report_ends_a_started_job_and_a_repeat_is_idempotent(agent, agent_client):
    job = agent_seed.claimed(agent, start_it=True)
    body = result_body(job, stdout="built", duration_seconds=2.5)

    first = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report", json=body)
    again = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report", json=body)

    assert (first.status_code, first.json()) == (200, {
        "job_id": job["job_id"], "attempt_id": job["attempt_id"], "status": "DONE", "idempotent": False})
    assert (again.status_code, again.json()["idempotent"]) == (200, True)
    assert agent_seed.status_of(job) == "DONE"


def test_report_with_a_different_result_after_the_end_conflicts(agent, agent_client):
    job = agent_seed.claimed(agent, start_it=True)
    agent_seed.report(agent["credential"], job, "DONE", stdout="first")

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report",
                                 json=result_body(job, stdout="second"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "terminal_conflict"


def test_report_of_a_result_that_needs_a_started_job_conflicts_on_a_claimed_one(agent, agent_client):
    job = agent_seed.claimed(agent)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report",
                                 json=result_body(job, "DONE"))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_state_conflict"
    assert agent_seed.status_of(job) == "CLAIMED"


@pytest.mark.parametrize("status,exit_code", [("DONE", 1), ("FAILED", 0)])
def test_report_with_an_exit_code_that_contradicts_the_status_is_refused(agent, agent_client, status, exit_code):
    job = agent_seed.claimed(agent, start_it=True)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report",
                                 json=result_body(job, status, exit_code=exit_code))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"
    assert agent_seed.status_of(job) == "STARTED"


@pytest.mark.parametrize("fields", [{"status": "BOGUS"}, {"duration_seconds": -1}, {"reported_at": "yesterday"},
                                    {"stdout": None}, {"extra": 1}])
def test_report_with_an_invalid_body_is_refused(agent, agent_client, fields):
    job = agent_seed.claimed(agent, start_it=True)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report",
                                 json={**result_body(job), **fields})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"


def test_report_of_an_unknown_job_is_not_found(agent, agent_client):
    job = {"lease_token": "lsh_x"}

    response = agent_client.post("/api/v1/agent/jobs/job_missing/att_missing/report", json=result_body(job))

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


def test_report_with_the_wrong_token_is_refused(agent, agent_client):
    job = agent_seed.claimed(agent, start_it=True)

    response = agent_client.post(f"/api/v1/agent/jobs/{job['job_id']}/{job['attempt_id']}/report",
                                 json=result_body({"lease_token": "lsh_wrong"}))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "lease_owner_mismatch"
