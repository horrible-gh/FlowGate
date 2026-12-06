"""AI-run jobs: why an unclaimed job was cancelled, queue waits, server-driven stage limits and settlement."""
import pytest

from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for
from flowgate.ai.agents.registry import AgentError
from testkit.seed import ai_agents as agent_seed

CLAIM_WAIT = agent_jobs.AI_CLAIM_WAIT_SECONDS + 1


def meta(job):
    return AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])


def keep_online(agent):
    agent_seed.report_in(agent["agent_id"], agent["credential"])


# ââ why a job nobody claimed was cancelled âââââââââââââââââââââââââââââ

def test_an_online_agent_that_never_polled_has_stopped_pulling_jobs(agent, pass_time):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_stopped")
    pass_time(CLAIM_WAIT)
    keep_online(agent)

    AgentJobService().advance_ai_jobs()

    row = meta(queued)
    assert (row["status"], row["end_reason"], row["terminal_cause"], row["claim_wait_cause"]) == (
        "CANCELLED", "not_claimed", "claim_timeout", "claim_polling_stopped")


def test_an_agent_without_a_recent_heartbeat_is_reported_offline(agent, pass_time):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_offline")
    pass_time(CLAIM_WAIT)

    AgentJobService().advance_ai_jobs()

    assert meta(queued)["claim_wait_cause"] == "agent_offline"


def test_an_agent_whose_claim_was_refused_is_reported_as_refused_even_while_online(pass_time):
    without_cli = agent_seed.registered(ai_cli=False)
    queued = agent_seed.enqueue(without_cli["agent_id"], run_id="run_refused")
    with pytest.raises(AgentError):
        agent_seed.claim(without_cli["credential"])
    pass_time(CLAIM_WAIT)
    keep_online(without_cli)

    AgentJobService().advance_ai_jobs()

    assert meta(queued)["claim_wait_cause"] == "claim_refused"


def test_an_online_agent_that_holds_jobs_and_did_not_poll_since_is_busy(pass_time):
    busy = agent_seed.registered(max_concurrent_jobs=2)
    agent_seed.claimed(busy, run_id="run_busy_first")
    pass_time(5)
    queued = agent_seed.enqueue(busy["agent_id"], run_id="run_busy_second")
    pass_time(CLAIM_WAIT)
    keep_online(busy)

    AgentJobService().advance_ai_jobs()

    assert meta(queued)["claim_wait_cause"] == "agent_busy"


def test_a_full_online_agent_keeps_the_queued_job_waiting_instead_of_cancelling_it(pass_time):
    full = agent_seed.registered(max_concurrent_jobs=1)
    agent_seed.claimed(full, run_id="run_full_first")
    queued = agent_seed.enqueue(full["agent_id"], run_id="run_full_second")
    pass_time(100)
    keep_online(full)
    AgentJobService().advance_ai_jobs()
    pass_time(30)
    keep_online(full)

    AgentJobService().advance_ai_jobs()

    assert meta(queued)["status"] == "NEW"
    pass_time(40)
    keep_online(full)
    assert agent_seed.claim(full["credential"])["job_id"] == queued["job_id"]


def test_a_claim_of_an_agent_cancels_the_unclaimed_jobs_of_others_past_the_limit(agent, pass_time):
    other = agent_seed.registered()
    stale = agent_seed.enqueue(other["agent_id"], run_id="run_stale")
    pass_time(CLAIM_WAIT)
    keep_online(agent)

    nothing = agent_seed.claim(agent["credential"])

    assert nothing is None
    assert meta(stale)["status"] == "CANCELLED"


# ââ stage limits of claimed and started jobs âââââââââââââââââââââââââââ

def test_a_claimed_job_that_is_not_started_in_time_is_asked_to_stop(agent, pass_time):
    job = agent_seed.claimed(agent, run_id="run_slow_start")
    pass_time(60)
    AgentJobService().renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])
    pass_time(35)

    AgentJobService().advance_ai_jobs()

    row = meta(job)
    assert (row["status"], bool(row["cancel_requested"])) == ("CLAIMED", True)


@pytest.mark.parametrize("timeout,asked_to_stop", [(30, True), (300, False), (0, False)])
def test_a_started_job_is_asked_to_stop_after_its_timeout_and_grace_unless_it_is_unlimited(
        agent, pass_time, timeout, asked_to_stop):
    job = agent_seed.claimed(agent, start_it=True, run_id=f"run_timeout_{timeout}", timeout_seconds=timeout)
    pass_time(60)
    AgentJobService().renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])
    pass_time(35)

    AgentJobService().advance_ai_jobs()

    row = meta(job)
    assert (row["status"], bool(row["cancel_requested"])) == ("STARTED", asked_to_stop)


def test_a_cancel_request_reaches_the_agent_through_its_next_renewal(agent):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_cancel_seen")

    outcome = AgentJobService().cancel_ai_job(job["job_id"], job["attempt_id"])
    renewal = AgentJobService().renew(agent["credential"], job["job_id"], job["attempt_id"], job["lease_token"])

    assert (outcome["status"], outcome["cancel_requested"], outcome["cancelled_unclaimed"]) == ("STARTED", True, False)
    assert renewal["cancel_requested"] is True


# ââ reading and settling âââââââââââââââââââââââââââââââââââââââââââââââ

def test_the_metadata_of_a_job_that_is_not_an_ai_run_is_not_found(agent):
    plain = agent_seed.enqueue(agent["agent_id"])

    with pytest.raises(AgentError) as raised:
        AgentJobService().get_ai_job(plain["job_id"], plain["attempt_id"])

    assert (raised.value.status, raised.value.code) == (404, "job_not_found")


def test_the_result_of_a_job_that_has_not_ended_cannot_be_collected(agent):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_early")
    plain = agent_seed.enqueue(agent["agent_id"])

    with pytest.raises(AgentError) as early:
        AgentJobService().collect_ai_result(queued["job_id"], queued["attempt_id"], retrieval_owner_for("run_early"))
    with pytest.raises(AgentError) as not_ai:
        AgentJobService().collect_ai_result(plain["job_id"], plain["attempt_id"], "owner")

    assert [(error.value.status, error.value.code) for error in (early, not_ai)] == [
        (409, "job_not_terminal"), (409, "job_not_terminal")]


def test_giving_up_retrieval_twice_is_harmless_and_hands_the_result_over(agent):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_release")
    owner = retrieval_owner_for("run_release")

    AgentJobService().release_ai_retrieval(queued["job_id"], queued["attempt_id"], owner)
    AgentJobService().release_ai_retrieval(queued["job_id"], queued["attempt_id"], owner)

    assert meta(queued)["retrieval_state"] == "handed_over"


def test_a_server_expired_job_stays_unsettled_until_its_run_token_is_fenced(agent, pass_time):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_fence")
    service = AgentJobService()
    pass_time(agent_jobs.LEASE_TTL_SECONDS + 1)
    service.advance_ai_jobs()

    unsettled = [row["job_id"] for row in service.unsettled_ai_jobs(ai_run_id="run_fence")]
    unfenced = [row["ai_run_id"] for row in service.unfenced_expired_ai_jobs()]
    runs = [row["ai_run_id"] for row in service.unsettled_ai_run_ids()]
    fenced = service.mark_fenced(ai_run_id="run_fence")

    assert unsettled == [job["job_id"]] and unfenced == ["run_fence"] and runs == ["run_fence"]
    assert fenced == 1
    assert service.unsettled_ai_jobs(ai_run_id="run_fence") == []
    assert service.unfenced_expired_ai_jobs() == [] and service.unsettled_ai_run_ids() == []


def test_unsettled_jobs_are_found_by_run_graph_execution_or_group_and_end_with_a_cancel(agent):
    service = AgentJobService()
    by_group = agent_seed.enqueue(agent["agent_id"], run_id="run_group", ai_group_id="grp_one")
    by_graph = agent_seed.enqueue(agent["agent_id"], run_id="run_graph", ai_group_id="grp_one", graph_exec_id="gx_one")

    assert service.unsettled_ai_jobs() == []
    assert [row["job_id"] for row in service.unsettled_ai_jobs(group_id="grp_one")] == [by_group["job_id"]]
    assert [row["job_id"] for row in service.unsettled_ai_jobs(graph_exec_ids=["gx_one"])] == [by_graph["job_id"]]
    assert [row["job_id"] for row in service.unsettled_ai_jobs(ai_run_id="run_graph")] == [by_graph["job_id"]]
    service.cancel_ai_job(by_group["job_id"], by_group["attempt_id"])
    service.cancel_ai_job(by_graph["job_id"], by_graph["attempt_id"])
    assert service.unsettled_ai_jobs(group_id="grp_one") == []
    assert service.unsettled_ai_run_ids() == []
