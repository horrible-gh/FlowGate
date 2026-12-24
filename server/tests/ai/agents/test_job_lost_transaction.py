"""On MySQL/MariaDB a job operation whose transaction was given up runs again as a whole, a limited number of times."""
import pytest

from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for
from testkit import db
from testkit.fakes import infra_db
from testkit.seed import ai_agents as agent_seed

CHANGED = (1020, "Record has changed since last read in table 'agent_jobs'")
WRITE = "UPDATE agent_jobs"


def own(job):
    return job["job_id"], job["attempt_id"]


def lost_once(store, statement=WRITE):
    return infra_db.refuse_in_driver(store, statement, *CHANGED, times=1)


def test_a_claim_starts_over_and_hands_the_job_out_once(store, agent):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_claim")

    with infra_db.mysql_rules(store):
        refused = lost_once(store, "UPDATE agent_jobs SET status='CLAIMED'")
        job = agent_seed.claim(agent["credential"])

    assert len(refused) == 1 and job["job_id"] == queued["job_id"] and job["stdin_text"] == "in"
    assert agent_seed.claim(agent["credential"]) is None
    assert agent_seed.start(agent["credential"], job)["status"] == "STARTED"


def test_start_renewal_and_report_of_a_job_start_over(store, agent):
    job = agent_seed.claimed(agent, run_id="run_steps")
    lease = (agent["credential"], *own(job), job["lease_token"])
    service, answers = AgentJobService(), []

    with infra_db.mysql_rules(store):
        for step in (service.started, service.renew,
                     lambda *of_agent: service.report(*of_agent, agent_seed.terminal("DONE", stdout="answer"))):
            refused = lost_once(store)
            answers.append((step(*lease)["status"], len(refused)))

    assert answers == [("STARTED", 1), ("STARTED", 1), ("DONE", 1)]
    collected = service.collect_ai_result(*own(job), retrieval_owner_for("run_steps"))
    assert (collected["collected"], collected["stdout"]) == (True, "answer")


def test_a_cancel_starts_over(store, agent):
    taken = agent_seed.claimed(agent)
    waiting = agent_seed.enqueue(agent["agent_id"], run_id="run_waiting")

    with infra_db.mysql_rules(store):
        refused = lost_once(store)
        cancelled = AgentJobService().cancel_ai_job(*own(waiting))
        refused_again = lost_once(store)
        asked = AgentJobService().request_cancel(*own(taken))

    assert (len(refused), len(refused_again)) == (1, 1)
    assert (cancelled["status"], cancelled["cancelled_unclaimed"]) == ("CANCELLED", True)
    assert asked == {"status": "CLAIMED", "cancel_requested": True}


@pytest.mark.parametrize("clean_up", ["advance_ai_jobs", "sweep_orphaned_ai_jobs"])
def test_the_clean_up_of_expired_jobs_starts_over(store, agent, pass_time, clean_up):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_expired")
    pass_time(agent_jobs.LEASE_TTL_SECONDS + 1)

    with infra_db.mysql_rules(store):
        refused = lost_once(store)
        getattr(AgentJobService(), clean_up)()

    row = AgentJobService().get_ai_job(*own(job))
    assert len(refused) == 1
    assert (row["status"], row["end_reason"]) == ("FAILED", "remote_termination_unconfirmed")


def test_a_conflict_that_does_not_end_is_raised_after_the_last_attempt(store, agent):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_conflict")

    with infra_db.mysql_rules(store):
        refused = infra_db.refuse_in_driver(store, WRITE, *CHANGED)
        with pytest.raises(Exception, match="Record has changed"):
            AgentJobService().cancel_ai_job(*own(queued))

    assert len(refused) == agent_jobs.JOB_TRANSACTION_ATTEMPTS
    assert AgentJobService().get_ai_job(*own(queued))["status"] == "NEW"


@pytest.mark.parametrize("error, in_callers_transaction", [(CHANGED, True), ((1064, "syntax"), False)],
                         ids=["inside a caller's transaction", "another error"])
def test_there_is_one_attempt_when_starting_over_cannot_help(store, agent, error, in_callers_transaction):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_single")

    with infra_db.mysql_rules(store):
        refused = infra_db.refuse_in_driver(store, WRITE, *error)
        with pytest.raises(Exception, match=error[1].split()[0]):
            if in_callers_transaction:
                with store.transaction():
                    AgentJobService().cancel_ai_job(*own(queued))
            else:
                AgentJobService().cancel_ai_job(*own(queued))

    assert len(refused) == 1


@pytest.mark.parametrize("error", [("database is locked",), CHANGED], ids=["locked", "changed"])
def test_another_database_raises_the_first_error_at_once(store, agent, error):
    if db.db_kind() == "mysql":
        pytest.skip("MySQL and MariaDB start over")
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_elsewhere")
    refused = infra_db.refuse_in_driver(store, WRITE, *error, times=1)

    with pytest.raises(Exception, match=error[-1].split()[0]):
        AgentJobService().cancel_ai_job(*own(queued))

    assert len(refused) == 1
    assert AgentJobService().get_ai_job(*own(queued))["status"] == "NEW"
