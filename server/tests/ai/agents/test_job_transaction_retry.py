"""A job operation whose transaction the server database ended runs again as a whole, a limited number of times."""
import pytest

from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for
from flowgate.ai.agents.registry import AgentError
from flowgate.infra.db.connection import is_transient_failure
from testkit import db
from testkit.fakes import infra_db
from testkit.seed import ai_agents as agent_seed

TERMINAL_WRITE = "child_exit_code="
READ_JOB = "FROM agent_jobs WHERE agent_jobs.job_id"


@pytest.fixture
def service(store):
    return AgentJobService(infra_db.as_server_store(store))


def own(job):
    return job["job_id"], job["attempt_id"]


def lease(agent, job):
    return agent["credential"], *own(job), job["lease_token"]


def test_two_passes_that_stamp_the_queue_in_opposite_orders_both_finish(store):
    if db.db_kind() != "postgres":
        pytest.skip("needs the deadlock detection of PostgreSQL")
    full = agent_seed.registered(max_concurrent_jobs=1)
    agent_seed.claimed(full, run_id="run_holds_the_slot")
    queued = [agent_seed.enqueue(full["agent_id"], run_id=f"run_waits_{n}") for n in range(2)]

    raised, errors = infra_db.cross_wait_stamps(store, lambda view: AgentJobService(view).advance_ai_jobs())

    assert raised == []
    assert [error.pgcode for error in errors] == ["40P01"] and is_transient_failure(errors[0])
    assert [AgentJobService().get_ai_job(*own(job))["status"] for job in queued] == ["NEW", "NEW"]


def test_a_claim_that_lost_its_transaction_hands_the_job_out_once(store, service, agent):
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_claim")
    seen = infra_db.lose_transaction(store, "UPDATE agent_jobs SET status='CLAIMED'", times=1)

    job = service.claim(agent["credential"])["job"]

    assert (seen.lost, seen.sent) == (1, 2)
    assert (own(job), job["stdin_text"]) == (own(queued), "in")
    assert service.renew(*lease(agent, job))["status"] == "CLAIMED"
    assert service.claim(agent["credential"]) is None


def test_a_renewal_that_lost_its_transaction_extends_the_lease(store, service, agent, agent_job_clock):
    job = agent_seed.claimed(agent, run_id="run_renew")
    agent_job_clock.advance(10)
    seen = infra_db.lose_transaction(store, "UPDATE agent_jobs SET lease_expires_at=", times=1)

    renewed = service.renew(*lease(agent, job))

    assert (seen.lost, seen.sent) == (1, 2)
    assert renewed["lease_expires_at"] > job["lease_expires_at"]


def test_a_start_that_lost_its_transaction_is_recorded_as_the_first_one(store, service, agent):
    job = agent_seed.claimed(agent, run_id="run_start")
    seen = infra_db.lose_transaction(store, "UPDATE agent_jobs SET status='STARTED'", times=1)

    outcome = service.started(*lease(agent, job))

    assert (seen.lost, seen.sent) == (1, 2)
    assert (outcome["status"], outcome["idempotent"]) == ("STARTED", False)
    assert service.get_ai_job(*own(job))["status"] == "STARTED"


def test_a_report_that_lost_its_transaction_keeps_the_output(store, service, agent):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_report")
    seen = infra_db.lose_transaction(store, TERMINAL_WRITE, times=1)

    outcome = service.report(*lease(agent, job), agent_seed.terminal("DONE", stdout="answer"))

    assert (seen.lost, seen.sent) == (1, 2)
    assert (outcome["status"], outcome["idempotent"]) == ("DONE", False)
    collected = service.collect_ai_result(*own(job), retrieval_owner_for("run_report"))
    assert (collected["collected"], collected["stdout"]) == (True, "answer")


@pytest.mark.parametrize("statement,call,answer", [
    ("agent_jobs(job_id,attempt_id,execution_type", lambda service, agent, queued, done: service.enqueue_remote_cli(
        command_line="echo ok", stdin_text="", cwd="work", timeout_seconds=1,
        target_agent_id=agent["agent_id"])["created"], True),
    ("agent_jobs.scrubbed_at IS NULL", lambda service, agent, queued, done: service.advance_ai_jobs(), None),
    ("status='CANCELLED'", lambda service, agent, queued, done: service.cancel_ai_job(*own(queued)),
     {"status": "CANCELLED", "cancel_requested": True, "cancelled_unclaimed": True}),
    ("retrieval_state='collected'", lambda service, agent, queued, done: service.collect_ai_result(
        *own(done), retrieval_owner_for("run_done"))["collected"], True),
    ("retrieval_state='handed_over'", lambda service, agent, queued, done: service.release_ai_retrieval(
        *own(done), retrieval_owner_for("run_done")), None),
    # One job cancelled, one handed over, one body scrubbed: the lost attempt is not counted.
    ("agent_jobs.scrubbed_at IS NULL",
     lambda service, agent, queued, done: service.sweep_orphaned_ai_jobs(lambda owner: False), 3),
    ("fenced_at=", lambda service, agent, queued, done: service.mark_fenced(ai_run_id="run_queued"), 1),
    ("SET cancel_requested=TRUE", lambda service, agent, queued, done: service.request_cancel(*own(queued)),
     {"status": "NEW", "cancel_requested": True}),
], ids=["enqueue", "advance", "cancel", "collect", "release", "sweep", "fence", "request cancel"])
def test_the_other_operations_answer_as_if_no_transaction_had_been_lost(store, service, agent, statement, call, answer):
    done = agent_seed.claimed(agent, start_it=True, run_id="run_done")
    agent_seed.report(agent["credential"], done, "DONE", stdout="answer")
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_queued")
    seen = infra_db.lose_transaction(store, statement, times=1)

    assert call(service, agent, queued, done) == answer

    assert (seen.lost, seen.sent) == (1, 2)


def test_an_operation_that_loses_every_attempt_raises_the_database_error(store, service, agent):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_unlucky")
    seen = infra_db.lose_transaction(store, TERMINAL_WRITE)

    with pytest.raises(Exception) as raised:
        service.report(*lease(agent, job), agent_seed.terminal("DONE"))

    assert is_transient_failure(raised.value)
    assert seen.lost == agent_jobs.JOB_TRANSACTION_ATTEMPTS == 5
    assert service.get_ai_job(*own(job))["status"] == "STARTED"


def test_an_operation_inside_a_callers_transaction_has_one_attempt(store, service, agent):
    job = agent_seed.claimed(agent, start_it=True, run_id="run_nested")
    seen = infra_db.lose_transaction(store, TERMINAL_WRITE)

    with pytest.raises(Exception) as raised, store.transaction():
        service.report(*lease(agent, job), agent_seed.terminal("DONE"))

    assert is_transient_failure(raised.value) and seen.lost == 1


def test_sqlite_raises_the_first_error(store, agent):
    if db.db_kind() != "sqlite":
        pytest.skip("a server database runs the operation again")
    job = agent_seed.claimed(agent, start_it=True, run_id="run_sqlite")
    seen = infra_db.lose_transaction(store, TERMINAL_WRITE)

    with pytest.raises(Exception) as raised:
        AgentJobService(store).report(*lease(agent, job), agent_seed.terminal("DONE"))

    assert is_transient_failure(raised.value) and seen.lost == 1


def test_a_refusal_is_answered_at_the_first_attempt(store, service, agent):
    job = agent_seed.claimed(agent, run_id="run_refusal")
    reads = infra_db.lose_transaction(store, READ_JOB, times=0)

    with pytest.raises(AgentError) as raised:
        service.renew(agent["credential"], *own(job), "lsh_other")

    assert (raised.value.code, reads.sent) == ("lease_owner_mismatch", 1)


def test_an_error_that_does_not_end_the_transaction_for_a_rival_is_raised_at_once(store, service, agent):
    job = agent_seed.claimed(agent, run_id="run_broken")
    reads = infra_db.lose_transaction(store, READ_JOB, times=0)
    infra_db.refuse_in_driver(store, "UPDATE agent_jobs SET lease_expires_at=", "injected")

    with pytest.raises(Exception, match="injected"):
        service.renew(*lease(agent, job))

    assert reads.sent == 1
