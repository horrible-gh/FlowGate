"""The state table of a remote CLI job: NEW -> CLAIMED -> STARTED -> one terminal state."""
import pytest

from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for
from flowgate.ai.agents.registry import AgentError
from testkit.fakes import infra_db
from testkit.seed import ai_agents as agent_seed

RENEWAL = "UPDATE agent_jobs SET lease_expires_at"
ALLOWED = [("CLAIMED", "REJECTED"), ("CLAIMED", "FAILED"), ("STARTED", "DONE"), ("STARTED", "FAILED"),
           ("STARTED", "CANCELLED"), ("STARTED", "TIMED_OUT")]
FORBIDDEN = [("CLAIMED", "DONE"), ("CLAIMED", "TIMED_OUT"), ("CLAIMED", "CANCELLED"), ("STARTED", "REJECTED")]


def reach(agent, state):
    return agent_seed.claimed(agent, start_it=state == "STARTED")


@pytest.mark.parametrize("state,reported", ALLOWED)
def test_a_report_the_state_allows_ends_the_job_in_that_state(agent, state, reported):
    job = reach(agent, state)

    outcome = agent_seed.report(agent["credential"], job, reported)

    assert outcome == {"job_id": job["job_id"], "attempt_id": job["attempt_id"], "status": reported,
                       "idempotent": False}
    assert agent_seed.status_of(job) == reported


@pytest.mark.parametrize("state,reported", FORBIDDEN)
def test_a_report_the_state_forbids_conflicts_and_leaves_the_job_where_it_was(agent, state, reported):
    job = reach(agent, state)

    with pytest.raises(AgentError) as raised:
        agent_seed.report(agent["credential"], job, reported)

    assert (raised.value.status, raised.value.code) == (409, "job_state_conflict")
    assert agent_seed.status_of(job) == state


def test_a_claimed_job_may_be_reported_cancelled_once_a_cancel_was_requested(agent):
    job = reach(agent, "CLAIMED")
    AgentJobService().request_cancel(job["job_id"], job["attempt_id"])

    outcome = agent_seed.report(agent["credential"], job, "CANCELLED")

    assert outcome["status"] == "CANCELLED"


def test_the_job_and_its_lease_are_the_agents_only_after_the_claim(agent):
    queued = agent_seed.enqueue(agent["agent_id"])

    assert (queued["status"], queued["created"]) == ("NEW", True)
    assert agent_seed.status_of(queued) == "NEW"
    job = agent_seed.claim(agent["credential"])
    assert job["job_id"] == queued["job_id"] and agent_seed.status_of(job) == "CLAIMED"
    assert agent_seed.start(agent["credential"], job)["status"] == "STARTED"
    assert agent_seed.status_of(job) == "STARTED"


def test_starting_twice_keeps_the_first_start_time(agent):
    job = reach(agent, "CLAIMED")

    first = agent_seed.start(agent["credential"], job)
    again = agent_seed.start(agent["credential"], job)

    assert (first["idempotent"], again["idempotent"]) == (False, True)
    assert again["started_at"] == first["started_at"]


def test_a_finished_job_cannot_be_renewed_started_or_reported_with_another_result(agent):
    job = reach(agent, "STARTED")
    agent_seed.report(agent["credential"], job, "DONE", stdout="one")
    service = AgentJobService()

    with pytest.raises(AgentError) as renewal:
        service.renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])
    with pytest.raises(AgentError) as start:
        agent_seed.start(agent["credential"], job)
    with pytest.raises(AgentError) as other:
        agent_seed.report(agent["credential"], job, "DONE", stdout="two")

    assert [(error.value.status, error.value.code) for error in (renewal, start, other)] == [
        (409, "lease_inactive"), (409, "lease_inactive"), (409, "terminal_conflict")]


def test_the_same_report_sent_again_is_answered_as_a_repeat(agent):
    job = reach(agent, "STARTED")
    agent_seed.report(agent["credential"], job, "FAILED", exit_code=3, stderr="boom")

    again = agent_seed.report(agent["credential"], job, "FAILED", exit_code=3, stderr="boom")

    assert (again["status"], again["idempotent"]) == ("FAILED", True)


@pytest.mark.parametrize("status,exit_code,message", [
    ("DONE", 2, "DONE requires exit_code 0"),
    ("FAILED", 0, "FAILED cannot have exit_code 0"),
    ("RUNNING", None, "Terminal status is required"),
])
def test_a_status_that_contradicts_the_exit_code_or_is_not_terminal_is_refused(agent, status, exit_code, message):
    job = reach(agent, "STARTED")

    with pytest.raises(AgentError) as raised:
        agent_seed.report(agent["credential"], job, status, exit_code=exit_code)

    assert (raised.value.status, raised.value.code, raised.value.message) == (422, "validation_failed", message)
    assert agent_seed.status_of(job) == "STARTED"


def test_a_report_longer_than_the_output_limit_is_stored_clipped_and_still_idempotent(agent):
    run_id = "run_clipped"
    job = agent_seed.claimed(agent, start_it=True, run_id=run_id)
    # One ASCII character, then two-byte characters: the limit falls in the middle of a character.
    huge = "a" + "é" * (agent_jobs.OUTPUT_LIMIT_BYTES // 2 + 10)

    outcome = agent_seed.report(agent["credential"], job, "DONE", stdout=huge, stderr="short")
    again = agent_seed.report(agent["credential"], job, "DONE", stdout=huge, stderr="short")
    collected = AgentJobService().collect_ai_result(job["job_id"], job["attempt_id"], retrieval_owner_for(run_id))

    assert outcome["status"] == "DONE" and outcome["idempotent"] is False
    assert again["idempotent"] is True
    assert collected["collected"] is True
    assert collected["stdout"] == "a" + "é" * (agent_jobs.OUTPUT_LIMIT_BYTES // 2 - 1)
    assert len(collected["stdout"].encode("utf-8")) <= agent_jobs.OUTPUT_LIMIT_BYTES
    assert collected["stderr"] == "short"


@pytest.mark.parametrize("stdout_truncated, stderr_truncated", [(True, False), (False, True)])
def test_the_collected_result_carries_the_truncation_the_agent_reported(agent, stdout_truncated, stderr_truncated):
    run_id = "run_truncated"
    job = agent_seed.claimed(agent, start_it=True, run_id=run_id)
    agent_seed.report(agent["credential"], job, "DONE", stdout="s", stdout_truncated=stdout_truncated,
                      stderr_truncated=stderr_truncated)

    collected = AgentJobService().collect_ai_result(job["job_id"], job["attempt_id"], retrieval_owner_for(run_id))

    assert (collected["collected"], collected["stdout_truncated"], collected["stderr_truncated"]) == (
        True, stdout_truncated, stderr_truncated)


def test_two_reports_that_differ_only_in_the_clipped_tail_conflict(agent):
    job = agent_seed.claimed(agent, start_it=True)
    body = "x" * agent_jobs.OUTPUT_LIMIT_BYTES

    agent_seed.report(agent["credential"], job, "DONE", stdout=body + "first tail")
    with pytest.raises(AgentError) as raised:
        agent_seed.report(agent["credential"], job, "DONE", stdout=body + "other tail")

    assert (raised.value.status, raised.value.code) == (409, "terminal_conflict")



def test_a_claimed_job_whose_lease_ran_out_is_queued_again_for_whoever_claims_next(agent, agent_job_clock):
    other = agent_seed.registered()
    queued = agent_seed.enqueue(None)
    first = agent_seed.claim(agent["credential"])
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)

    second = agent_seed.claim(other["credential"])

    assert first["job_id"] == second["job_id"] == queued["job_id"]
    assert first["lease_token"] != second["lease_token"]
    with pytest.raises(AgentError) as late:
        AgentJobService().renew(agent["credential"], first["job_id"], first["attempt_id"], first["lease_token"])
    assert late.value.code == "lease_owner_mismatch"


def test_a_started_job_whose_lease_ran_out_fails_and_is_never_run_again(agent, agent_job_clock):
    job = reach(agent, "STARTED")
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS + 1)

    nothing = agent_seed.claim(agent["credential"])

    assert nothing is None
    assert agent_seed.status_of(job) == "FAILED"
    with pytest.raises(AgentError) as raised:
        agent_seed.report(agent["credential"], job, "DONE")
    assert raised.value.code == "terminal_conflict"


def test_a_renewed_lease_keeps_a_started_job_running_past_the_first_expiry(agent, agent_job_clock):
    job = reach(agent, "STARTED")
    agent_job_clock.advance(agent_jobs.LEASE_TTL_SECONDS - 10)

    renewed = AgentJobService().renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])
    agent_job_clock.advance(20)

    assert renewed["lease_expires_at"] > job["lease_expires_at"]
    assert agent_seed.claim(agent["credential"]) is None
    assert agent_seed.status_of(job) == "STARTED"


@pytest.mark.parametrize("state", ["CLAIMED", "STARTED"])
def test_a_renewal_in_the_moment_of_the_last_one_keeps_the_lease_under_mysql_rules(
        store, agent, agent_job_clock, state):
    agent_job_clock.stand_still()
    job = reach(agent, state)
    lease = (agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])

    with infra_db.mysql_rules(store) as sent:
        renewed = [AgentJobService().renew(*lease) for _ in range(2)]

    assert [(answer["status"], answer["lease_expires_at"]) for answer in renewed] == [
        (state, job["lease_expires_at"])] * 2
    assert sum(text.startswith(RENEWAL) for text in sent) == 2


def test_a_renewal_that_finds_the_lease_with_another_owner_is_refused_under_mysql_rules(store, agent, agent_job_clock):
    agent_job_clock.stand_still()
    job = reach(agent, "STARTED")

    with infra_db.mysql_rules(store):
        infra_db.before_statement(store, RENEWAL, lambda: store._execute(
            "UPDATE agent_jobs SET lease_token=? WHERE job_id=?", ["lsh_other", job["job_id"]]))
        with pytest.raises(AgentError) as raised:
            AgentJobService().renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])

    assert (raised.value.status, raised.value.code) == (409, "lease_inactive")


def test_a_cancel_request_on_a_queued_job_is_seen_by_the_claim_and_allows_a_cancelled_report(agent):
    queued = agent_seed.enqueue(agent["agent_id"])

    requested = AgentJobService().request_cancel(queued["job_id"], queued["attempt_id"])
    job = agent_seed.claim(agent["credential"])
    agent_seed.report(agent["credential"], job, "CANCELLED")

    assert requested == {"status": "NEW", "cancel_requested": True}
    assert job["cancel_requested"] is True
    assert agent_seed.status_of(job) == "CANCELLED"


def test_a_cancel_request_on_a_finished_job_changes_nothing(agent):
    job = reach(agent, "STARTED")
    agent_seed.report(agent["credential"], job, "DONE")

    outcome = AgentJobService().request_cancel(job["job_id"], job["attempt_id"])

    assert outcome == {"status": "DONE", "cancel_requested": False}


def test_a_cancel_request_for_an_unknown_job_is_not_found():
    with pytest.raises(AgentError) as raised:
        AgentJobService().request_cancel("job_missing", "att_missing")

    assert (raised.value.status, raised.value.code) == (404, "job_not_found")
