"""Jobs queued for a full Agent: the order they are written in and how often their wait is stamped."""
import pytest

from flowgate.ai.agents.jobs import AgentJobService
from testkit.fakes import infra_db
from testkit.seed import ai_agents as agent_seed

WAIT_STAMP = "SET capacity_wait_at"
OLDEST_FIRST = ["job_c", "job_a", "job_b"]


def keep_online(agent):
    agent_seed.report_in(agent["agent_id"], agent["credential"])


def queue_out_of_order(clock, first_agent, second_agent):
    """Three jobs, two of them created at the same moment; neither the insertion nor the ids alone give their order."""
    clock.stop()
    for job_id, agent, created_after in (("job_b", first_agent, 10), ("job_c", first_agent, 0),
                                         ("job_a", second_agent, 10)):
        clock.advance(created_after)
        agent_seed.enqueue(agent["agent_id"], run_id=f"run_{job_id}", job_id=job_id)
        clock.advance(-created_after)
    clock.advance(20)


def job_ids(written):
    return [value for params in written for value in params if str(value).startswith("job_")]


def test_waiting_jobs_are_stamped_oldest_first(store, agent_job_clock):
    agents = [agent_seed.registered(max_concurrent_jobs=1) for _ in range(2)]
    for number, agent in enumerate(agents):
        agent_seed.claimed(agent, run_id=f"run_running_{number}")
    queue_out_of_order(agent_job_clock, *agents)
    view, written = infra_db.record_writes(store, WAIT_STAMP)

    AgentJobService(view).advance_ai_jobs()

    assert job_ids(written) == OLDEST_FIRST


def test_orphaned_jobs_are_cancelled_oldest_first(store, agent, agent_job_clock):
    queue_out_of_order(agent_job_clock, agent, agent_seed.registered())
    view, written = infra_db.record_writes(store, "end_reason='cancelled_before_claim'")

    AgentJobService(view).sweep_orphaned_ai_jobs(lambda owner: False)

    assert job_ids(written) == OLDEST_FIRST


def test_jobs_past_their_timeout_are_asked_to_stop_oldest_first(store, agent, agent_job_clock):
    queue_out_of_order(agent_job_clock, agent, agent)
    for _ in OLDEST_FIRST:
        agent_seed.start(agent["credential"], agent_seed.claim(agent["credential"]))
    agent_job_clock.advance(95)
    view, written = infra_db.record_writes(store, "AND status='STARTED' AND cancel_requested=FALSE")

    AgentJobService(view).advance_ai_jobs()

    assert job_ids(written) == OLDEST_FIRST


@pytest.fixture
def waiting(store):
    """``(full Agent, its running job, the job queued behind it)``."""
    full = agent_seed.registered(max_concurrent_jobs=1)
    running = agent_seed.claimed(full, start_it=True, run_id="run_running", timeout_seconds=600)
    return full, running, agent_seed.enqueue(full["agent_id"], run_id="run_waiting")


def test_a_wait_is_stamped_again_only_after_thirty_seconds(store, waiting, pass_time):
    full, _running, queued = waiting
    view, written = infra_db.record_writes(store, WAIT_STAMP)
    service, stamps = AgentJobService(view), []

    for seconds in (0, 28, 3):
        pass_time(seconds)
        keep_online(full)
        service.advance_ai_jobs()
        stamps.append(len(written))

    assert stamps == [1, 1, 2]
    assert service.get_ai_job(queued["job_id"], queued["attempt_id"])["status"] == "NEW"


def test_a_job_can_still_be_claimed_seventy_five_seconds_after_the_slot_became_free(waiting, pass_time):
    full, running, queued = waiting
    service = AgentJobService()
    pass_time(60)
    keep_online(full)
    service.renew(full["credential"], running["job_id"], running["attempt_id"], running["lease_token"])
    pass_time(28)
    keep_online(full)
    service.advance_ai_jobs()
    agent_seed.report(full["credential"], running, "DONE")
    pass_time(75)
    keep_online(full)

    service.advance_ai_jobs()

    assert agent_seed.claim(full["credential"])["job_id"] == queued["job_id"]
