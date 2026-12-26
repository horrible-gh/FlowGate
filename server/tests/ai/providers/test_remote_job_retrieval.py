"""Retrieval of a remote AI Job: only its executor collects the output, a sweep settles the orphans."""
import uuid

import pytest

from flowgate.account.identity.repository import tokens as stored_tokens
from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for
from flowgate.ai.agents.registry import AgentError, AgentService
from flowgate.ai.invoke.engine import admission_recovery, runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, remote_api, remote_supervisor
from testkit import seed
from testkit.fakes.ai_providers import ok_chat
from testkit.seed import ai_roles
from testkit.seed.ai_providers import add_agent

TOKEN = "fgt_secret_token_0129_value"
BASE = "https://api.example.test/v1"
DONE = {"status": "DONE", "exit_code": 0, "stdout": "late", "stderr": "", "stdout_truncated": False,
        "stderr_truncated": False, "diagnostics": None, "end_reason": None, "duration_seconds": 1.0,
        "reported_at": "2026-01-01T00:00:01Z"}


@pytest.fixture(autouse=True)
def agent_pepper(monkeypatch, store):
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER", "test-only-pepper")


@pytest.fixture
def agent(store):
    """A registered Agent that reported ``ai_cli``: its id and credential."""
    service = AgentService()
    agent_id = service.create({"name": "Agent " + uuid.uuid4().hex[:8]})["agent_id"]
    token = service.issue(agent_id)["enrollment_token"]
    credential = service.enroll({"enrollment_token": token, "protocol_version": 1})["agent_credential"]
    service.heartbeat(credential, {
        "agent_id": agent_id, "protocol_version": 1, "agent_version": "test", "os": "linux",
        "architecture": "x86_64", "reported_capabilities": {"ai_cli": True, "ai_api": True, "storage": False}})
    return {"agent_id": agent_id, "credential": credential}


def enqueue(agent, run_id, owner=None):
    job_id = "job_" + uuid.uuid4().hex[:12]
    AgentJobService().enqueue_remote_cli(
        command_line="c", stdin_text=TOKEN, cwd=f"flowgate-runs/{job_id}", timeout_seconds=30, job_id=job_id,
        attempt_id="a", target_agent_id=agent["agent_id"], ai_run_id=run_id,
        retrieval_owner=owner or retrieval_owner_for(run_id))
    return job_id


def reported(agent, job_id, stdout="secret output"):
    """Claim the Job, run it and report it done; returns the claimed Job."""
    jobs = AgentJobService()
    job = jobs.claim(agent["credential"])["job"]
    assert job["job_id"] == job_id
    jobs.started(agent["credential"], job_id, "a", job["lease_token"])
    jobs.report(agent["credential"], job_id, "a", job["lease_token"], {
        "status": "DONE", "exit_code": 0, "stdout": stdout, "stderr": "", "stdout_truncated": False,
        "stderr_truncated": False, "diagnostics": None, "end_reason": None, "duration_seconds": 1.0,
        "reported_at": "2026-01-01T00:00:01Z"})
    return job


def test_enqueue_of_an_ai_job_requires_a_target_agent(agent):
    with pytest.raises(AgentError) as raised:
        AgentJobService().enqueue_remote_cli(command_line="c", stdin_text="s", cwd="flowgate-runs/x",
                                             timeout_seconds=3, ai_run_id="run_x", retrieval_owner="o")

    assert (raised.value.status, raised.value.code) == (422, "validation_failed")


def test_output_is_collected_only_by_the_retrieval_owner_of_a_live_run(agent):
    run_id = "run_" + uuid.uuid4().hex[:8]
    owner = retrieval_owner_for(run_id)
    job_id = enqueue(agent, run_id)
    jobs = AgentJobService()

    job = reported(agent, job_id)
    stolen = jobs.collect_ai_result(job_id, "a", "proc_other:" + run_id)
    swept = jobs.sweep_orphaned_ai_jobs(lambda candidate: candidate == owner)
    own = jobs.collect_ai_result(job_id, "a", owner)

    assert job["stdin_text"] == TOKEN
    assert stolen["collected"] is False and stolen["stdout"] is None
    assert swept == 0
    assert own["collected"] is True and own["stdout"] == "secret output"
    assert jobs.get_ai_job(job_id, "a")["retrieval_state"] == "collected"


def reported_without_owner(agent, store):
    """A reported Job whose output still waits for retrieval but whose row names no owner."""
    job_id = enqueue(agent, "run_" + uuid.uuid4().hex[:8])
    reported(agent, job_id)
    store._execute("UPDATE agent_jobs SET retrieval_owner = NULL WHERE job_id = ?", [job_id])
    return job_id


def stored_retrieval(store, job_id):
    row = store._fetch_one("SELECT retrieval_state, stdout, scrubbed_at FROM agent_jobs WHERE job_id = ?", [job_id])
    return row["retrieval_state"], row["stdout"], row["scrubbed_at"]


def test_a_caller_without_an_owner_does_not_collect_the_output_of_a_job_without_one(agent, store):
    job_id = reported_without_owner(agent, store)

    result = AgentJobService().collect_ai_result(job_id, "a", None)

    assert result["collected"] is False and result["stdout"] is None
    assert stored_retrieval(store, job_id) == ("pending", "secret output", None)


def test_a_caller_without_an_owner_does_not_release_a_job_without_one(agent, store):
    job_id = reported_without_owner(agent, store)

    AgentJobService().release_ai_retrieval(job_id, "a", None)

    assert stored_retrieval(store, job_id) == ("pending", "secret output", None)


def test_sweep_of_a_gone_owner_hands_the_output_over_and_scrubs_it(agent):
    run_id = "run_" + uuid.uuid4().hex[:8]
    job_id = enqueue(agent, run_id)
    jobs = AgentJobService()
    reported(agent, job_id)

    swept = jobs.sweep_orphaned_ai_jobs(lambda candidate: False)

    meta = jobs.get_ai_job(job_id, "a")
    late = jobs.collect_ai_result(job_id, "a", retrieval_owner_for(run_id))
    assert swept >= 1 and meta["retrieval_state"] == "handed_over" and meta["scrubbed_at"]
    assert late["collected"] is False and late["stdout"] is None


def test_startup_sweep_cancels_an_unclaimed_job_of_a_previous_process(agent):
    job_id = enqueue(agent, "run_" + uuid.uuid4().hex[:8], owner="proc_previous:run_o")
    jobs = AgentJobService()

    swept = jobs.sweep_orphaned_ai_jobs()

    assert swept == 1 and jobs.get_ai_job(job_id, "a")["status"] == "CANCELLED"
    assert jobs.claim(agent["credential"]) is None


def claimed(agent, run_id, *, start=False):
    """Enqueue a Job of ``run_id`` and claim it (and start it with ``start``); returns ``(job_id, claimed Job)``."""
    job_id = enqueue(agent, run_id)
    jobs = AgentJobService()
    job = jobs.claim(agent["credential"])["job"]
    if start:
        jobs.started(agent["credential"], job_id, "a", job["lease_token"])
    return job_id, job


@pytest.mark.parametrize("start", [False, True])
def test_a_job_whose_lease_runs_out_is_failed_unconfirmed_and_never_queued_again(agent, agent_job_clock, start):
    job_id, _job = claimed(agent, "run_lease_" + str(start), start=start)
    jobs = AgentJobService()

    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)
    jobs.advance_ai_jobs()

    meta = jobs.get_ai_job(job_id, "a")
    assert (meta["status"], meta["end_reason"], meta["terminal_cause"]) == (
        "FAILED", "remote_termination_unconfirmed", "server_expired")
    assert jobs.claim(agent["credential"]) is None


def test_a_renewed_lease_keeps_a_started_job_alive_past_the_first_expiry(agent, agent_job_clock):
    job_id, job = claimed(agent, "run_renew", start=True)
    jobs = AgentJobService()

    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS - 10)
    jobs.renew(agent["credential"], job_id, "a", job["lease_token"])
    agent_job_clock.advance(20)
    jobs.advance_ai_jobs()

    meta = jobs.get_ai_job(job_id, "a")
    assert (meta["status"], meta["end_reason"]) == ("STARTED", None)


def test_renewing_and_reporting_after_the_lease_ran_out_are_refused_and_the_job_stays_failed(agent, agent_job_clock):
    job_id, job = claimed(agent, "run_late", start=True)
    jobs = AgentJobService()
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)

    with pytest.raises(AgentError) as renewal:
        jobs.renew(agent["credential"], job_id, "a", job["lease_token"])
    with pytest.raises(AgentError) as report:
        jobs.report(agent["credential"], job_id, "a", job["lease_token"], DONE)

    assert (renewal.value.status, renewal.value.code) == (409, "lease_inactive")
    assert (report.value.status, report.value.code) == (409, "terminal_conflict")
    jobs.advance_ai_jobs()  # a refused call rolls its own settling back; the next accepted pass keeps it
    assert jobs.get_ai_job(job_id, "a")["status"] == "FAILED"


def test_a_cancel_before_the_claim_wins_and_the_agent_gets_nothing(agent):
    job_id = enqueue(agent, "run_cancel_first")
    jobs = AgentJobService()

    outcome = jobs.cancel_ai_job(job_id, "a")

    assert (outcome["status"], outcome["cancelled_unclaimed"]) == ("CANCELLED", True)
    assert jobs.get_ai_job(job_id, "a")["end_reason"] == "cancelled_before_claim"
    assert jobs.claim(agent["credential"]) is None


def test_a_cancel_after_the_claim_asks_the_agent_to_stop_and_its_cancelled_report_ends_the_job(agent):
    job_id, job = claimed(agent, "run_cancel_after")
    jobs = AgentJobService()

    outcome = jobs.cancel_ai_job(job_id, "a")
    renewal = jobs.renew(agent["credential"], job_id, "a", job["lease_token"])
    jobs.report(agent["credential"], job_id, "a", job["lease_token"],
                {**DONE, "status": "CANCELLED", "exit_code": None, "stdout": ""})

    assert (outcome["status"], outcome["cancel_requested"], outcome["cancelled_unclaimed"]) == ("CLAIMED", True, False)
    assert renewal["cancel_requested"] is True
    meta = jobs.get_ai_job(job_id, "a")
    assert (meta["status"], meta["terminal_cause"]) == ("CANCELLED", "agent_report")


def test_a_job_nobody_claims_in_time_is_cancelled_as_not_claimed(agent, agent_job_clock):
    job_id = enqueue(agent, "run_unclaimed")
    jobs = AgentJobService()

    agent_job_clock.advance(agent_jobs.AI_CLAIM_WAIT_SECONDS + 1)
    jobs.advance_ai_jobs()

    meta = jobs.get_ai_job(job_id, "a")
    assert (meta["status"], meta["end_reason"], meta["terminal_cause"]) == ("CANCELLED", "not_claimed", "claim_timeout")
    assert jobs.claim(agent["credential"]) is None


# ── run-less calls (connection test, AI evaluation, title) and the periodic supervisor ──────────────

def test_probe_call_survives_a_supervisor_tick_while_the_agent_works(pull):
    """A probe id has no run record. The supervisor must not take its Job for an orphan mid-flight (cancel
    requested and retrieval handed over), or every AI evaluation on a remote API connection would end as
    remote_result_unavailable."""
    agent, seen = add_agent(), {}

    def answer(worker, job):
        remote_supervisor.tick()   # one supervisor tick lands while the Agent runs curl
        meta = AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])
        seen.update(meta, held=agent_jobs.retrieval_held_in_process(retrieval_owner_for(meta["ai_run_id"])))
        ok_chat("survived the tick")(worker, job)

    pull(agent, answer)
    outcome = provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="m", credential="sk-test-key", prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=remote_api.probe_transport(agent["agent_id"], None, None))

    assert seen["held"] is True and not seen["cancel_requested"] and seen["retrieval_state"] == "pending"
    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "survived the tick")
    meta = AgentJobService().get_ai_job(seen["job_id"], seen["attempt_id"])
    assert meta["retrieval_state"] == "collected" and meta["scrubbed_at"]
    # Released with the result: the owner is no longer held, so a later orphan is still swept.
    assert agent_jobs.retrieval_held_in_process(retrieval_owner_for(meta["ai_run_id"])) is False


def test_fencing_without_a_run_revokes_no_token_of_a_job_that_has_none(agent, store, document, admin_user):
    token_id = seed.tokens.issue_worker_token(document, admin_user)["token_id"]
    job = AgentJobService().enqueue_remote_cli(command_line="c", stdin_text="s", cwd="flowgate-runs/x",
                                               timeout_seconds=3, target_agent_id=agent["agent_id"])
    store._execute("UPDATE agent_jobs SET ai_token_id = ? WHERE job_id = ?", [token_id, job["job_id"]])

    assert remote_supervisor._fence_run(AgentJobService(), None) is True

    assert stored_tokens.get_by_id(token_id)["revoked_at"] is None


def test_restart_recovery_without_a_run_takes_no_execution_that_has_none(flow):
    ai_roles.unnamed_execution(ai_roles.stage_attempt(flow))

    assert admission_recovery.resume_remote_held_recovery(None) == []


def test_retrieval_hold_is_per_process_and_counted():
    owner = retrieval_owner_for("probe_hold")
    assert agent_jobs.retrieval_held_in_process(owner) is False
    with agent_jobs.holding_retrieval(owner):
        with agent_jobs.holding_retrieval(owner):
            assert agent_jobs.retrieval_held_in_process(owner) is True
        assert agent_jobs.retrieval_held_in_process(owner) is True
    assert agent_jobs.retrieval_held_in_process(owner) is False
    with pytest.raises(RuntimeError):
        with agent_jobs.holding_retrieval(owner):
            raise RuntimeError("watch failed")
    assert agent_jobs.retrieval_held_in_process(owner) is False
    # An owner written by another process is never "held here".
    assert agent_jobs.retrieval_held_in_process("proc_previous:probe_hold") is False
