"""A remote CLI attempt outlives a database error that passes, and ends only when it keeps failing.

The watch is run as ``remote._watch`` on a scripted Job; the result retrieval and the end of a lost watch are run
through ``remote.execute`` on the real Agent job queue with its first calls failing.
"""
import pytest

from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.agents.registry import AgentError
from flowgate.ai.invoke.engine.providers import remote as provider_remote
from testkit.fakes.ai_providers import completes
from testkit.fakes.ai_watchdog import (  # noqa: F401 -- fixtures
    FlakyJobs, deadlock, flaky_queue, lost_connection, pool_timeout, waits, watchdog)
from testkit.seed.ai_providers import add_agent, remote_cli_provider, remote_cli_run

NINE_DELAYS = [1, 2, 3, 4, 5, 5, 5, 5, 5]
RUNNING, ENDED = (500.0, "STARTED"), (500.0, "DONE")


def failures(count, error=deadlock):
    return [error() for _ in range(count)]


def refused_after_a_lost_connection():
    error = AgentError(409, "job_not_terminal", "AI Job is not terminal")
    error.__cause__ = lost_connection()
    return error


def job_run(cancel_event, **fields):
    return {"run_id": "r-1", "group_id": "g", "started_mono": 0.0, "timeout_sec": 100,
            "cancel_event": cancel_event, **fields}


def watch(jobs, run):
    info = {}
    return provider_remote._watch(jobs, run, "job-1", "att-1", info), info


@pytest.mark.parametrize("error", [deadlock, lost_connection, pool_timeout])
@pytest.mark.parametrize("call", ["advance_ai_jobs", "get_ai_job"])
def test_one_temporary_failure_does_not_end_the_watch(watchdog, waits, call, error):
    reads = [RUNNING, ENDED] if call == "advance_ai_jobs" else [ENDED]
    jobs = FlakyJobs(watchdog, reads, **{call: [error()]})

    row, info = watch(jobs, job_run(waits.event()))

    assert row["status"] == info["status"] == "DONE"
    assert jobs.count("cancel_ai_job") == 0 and waits.asked == [("event", 1)]


def test_a_job_that_ended_is_seen_in_the_round_whose_stage_update_failed(watchdog, waits):
    jobs = FlakyJobs(watchdog, [RUNNING] * 9 + [ENDED], advance_ai_jobs=failures(10))

    row, _info = watch(jobs, job_run(waits.event()))

    assert row["status"] == "DONE" and jobs.count("advance_ai_jobs") == 10


def test_a_round_without_a_failure_starts_the_count_again(watchdog, waits):
    jobs = FlakyJobs(watchdog, [RUNNING, ENDED], get_ai_job=[*failures(9), None, *failures(9)])

    row, _info = watch(jobs, job_run(waits.event()))

    delays = [("event", seconds) for seconds in NINE_DELAYS]
    assert row["status"] == "DONE" and jobs.count("cancel_ai_job") == 0
    assert waits.asked == [*delays, ("event", provider_remote.REMOTE_POLL_SEC), *delays]


def test_a_working_state_read_does_not_hide_a_stage_update_that_keeps_failing(watchdog, waits):
    errors = failures(10)
    jobs = FlakyJobs(watchdog, [RUNNING], advance_ai_jobs=errors)

    with pytest.raises(type(errors[-1])) as raised:
        watch(jobs, job_run(waits.event()))

    assert raised.value is errors[-1] and jobs.count("get_ai_job") == 10
    assert waits.asked == [("event", seconds) for seconds in NINE_DELAYS]


@pytest.mark.parametrize("error", [
    ValueError("bad row"), AgentError(404, "job_not_found", "Agent Job not found"),
    refused_after_a_lost_connection()], ids=["other", "agent_error", "agent_error_from_a_lost_connection"])
@pytest.mark.parametrize("call", ["advance_ai_jobs", "get_ai_job"])
def test_any_other_error_ends_the_watch_at_once(watchdog, waits, call, error):
    jobs = FlakyJobs(watchdog, [RUNNING, ENDED], **{call: [error]})

    with pytest.raises(type(error)) as raised:
        watch(jobs, job_run(waits.event()))

    assert raised.value is error and waits.asked == []


def test_a_user_cancel_goes_out_while_the_state_is_unreadable_and_is_sent_again(watchdog, waits):
    jobs = FlakyJobs(watchdog, [RUNNING], get_ai_job=failures(2), cancel_ai_job=failures(1))

    row, info = watch(jobs, job_run(waits.event(is_set=True)))

    assert row["status"] == "CANCELLED" and info["cancel_reason"] == "cancel"
    assert jobs.count("cancel_ai_job") == 2


def test_a_user_cancel_during_the_wait_after_a_failure_goes_out_in_the_next_round(watchdog, waits):
    cancel = waits.event(set_by_wait=True)
    jobs = FlakyJobs(watchdog, [RUNNING], get_ai_job=failures(2))

    row, info = watch(jobs, job_run(cancel))

    assert row["status"] == "CANCELLED" and info["cancel_reason"] == "cancel"
    assert waits.asked == [("event", 1), ("sleep", 2)]


def test_a_cancel_that_keeps_failing_waits_between_its_ten_attempts(watchdog, waits):
    jobs, run = FlakyJobs(watchdog, [RUNNING], cancel_ai_job=failures(10)), job_run(waits.event(is_set=True))
    info = {}

    with pytest.raises(Exception, match="deadlock detected"):
        provider_remote._watch(jobs, run, "job-1", "att-1", info)

    assert jobs.count("cancel_ai_job") == 10 and "cancel_reason" not in info
    assert waits.asked == [("sleep", seconds) for seconds in NINE_DELAYS]


def test_the_time_limit_is_kept_while_the_state_is_unreadable_and_marked_once(watchdog, waits):
    jobs = FlakyJobs(watchdog, [(900.0, "STARTED")], get_ai_job=failures(1), cancel_ai_job=failures(1))
    run = job_run(waits.event(), started_mono=1.0, chat_timeout_policy=True, chat_timeout_sec=0)

    row, info = watch(jobs, run)

    assert row["status"] == "CANCELLED" and info["cancel_reason"] == "absolute_cap"
    assert jobs.count("cancel_ai_job") == 2
    assert (run["watchdog_kill"]["kind"], run["watchdog_kill"]["elapsed_sec"]) == ("absolute_cap", 499)


def test_a_no_progress_cancel_that_failed_is_sent_again(watchdog, waits):
    jobs = FlakyJobs(watchdog, [(0.0, "STARTED"), (500.0, "STARTED")], cancel_ai_job=failures(1))
    run = job_run(waits.event())

    row, info = watch(jobs, run)

    assert row["status"] == "CANCELLED" and info["cancel_reason"] == "no_progress"
    assert jobs.count("cancel_ai_job") == 2 and run["watchdog_kill"]["kind"] == "no_progress"


def execute(agent, waits):
    run = remote_cli_run(cancel_event=waits.event())
    return provider_remote.execute(remote_cli_provider(agent["agent_id"]), "p", run), run


@pytest.mark.parametrize("count", [1, 9])
def test_the_output_is_kept_when_its_retrieval_fails_at_first(pull, waits, flaky_queue, count):
    agent, queue = add_agent(), flaky_queue(collect_ai_result=failures(count))
    pull(agent, completes("line one\n\nfinal answer"))

    result, run = execute(agent, waits)

    assert result == ("started_ok", None) and run["last_message"] == "line one\n\nfinal answer"
    assert queue.count("collect_ai_result") == count + 1 and run["remote_job_active"] is False
    assert [entry for entry in waits.asked if entry[0] == "sleep"] == [("sleep", s) for s in NINE_DELAYS[:count]]


@pytest.mark.parametrize("errors, calls", [(failures(10), 10), ([ValueError("bad row")], 1)],
                         ids=["ten_in_a_row", "other_error"])
def test_a_result_that_stays_out_of_reach_is_reported_as_lost(pull, waits, flaky_queue, errors, calls):
    agent, queue = add_agent(), flaky_queue(collect_ai_result=errors)
    pull(agent, completes())

    result, _run = execute(agent, waits)

    assert result == ("spawn_failed", f"{provider_remote.RESULT_LOST}: retrieval_failed")
    assert queue.count("collect_ai_result") == calls


@pytest.mark.parametrize("cancel_errors, job_status, active", [([], "CANCELLED", False), (failures(1), "NEW", True)],
                         ids=["cancel_accepted", "cancel_failed"])
def test_ten_failures_in_a_row_cancel_the_job_and_report_the_lost_watch(waits, flaky_queue, cancel_errors, job_status,
                                                                         active):
    agent = add_agent()
    queue = flaky_queue(advance_ai_jobs=failures(10), cancel_ai_job=cancel_errors)

    result, run = execute(agent, waits)

    assert result == ("spawn_failed", f"{provider_remote.WATCH_LOST}: watch_failed")
    assert run["remote_final_failure"]["code"] == "remote_job_watch_failed"
    assert queue.count("advance_ai_jobs") == 10 and queue.count("cancel_ai_job") == 1
    info = run["remote_job"]
    assert AgentJobService().get_ai_job(info["job_id"], info["attempt_id"])["status"] == job_status
    assert run["remote_job_active"] is active
