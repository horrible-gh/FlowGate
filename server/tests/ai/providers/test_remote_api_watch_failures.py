"""A model call of a remote API connection outlives a database error that passes, and one that does not ends the run.

The watch runs as ``AgentTransport._watch`` on a scripted Job. How a lost Job ends the run is shown on the provider
chain with the real API tool loop, the real Agent job queue and a second connection behind the remote one.
"""
import logging
import threading

import pytest

from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.agents.registry import AgentError, AgentService
from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import (
    api as provider_api, remote as provider_remote, remote_api, remote_supervisor, terminal)
from testkit.fakes.ai_providers import in_turn, ok_chat, starts
from testkit.fakes.ai_watchdog import (  # noqa: F401 -- fixtures
    FlakyJobs, api_waits, api_watch, deadlock, enqueue_answer_lost, flaky_queue, lost_connection, lost_watch,
    pool_timeout, row_refused, waits, watchdog)
from testkit.seed.ai_providers import add_agent, api_worker_run, register_remote_api, remote_api_provider

BASE = "https://api.example.test/v1"
NINE_DELAYS = [("sleep", seconds) for seconds in (1, 2, 3, 4, 5, 5, 5, 5, 5)]
RUNNING, ENDED = (500.0, "STARTED"), (500.0, "DONE")
NEXT = {"id": "aip_next", "name": "Next", "exec_type": "api", "kind": "openai", "api_base_url": BASE, "api_model": "m"}


def failures(count, error=deadlock):
    return [error() for _ in range(count)]


# ── the watch ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("error", [deadlock, lost_connection, pool_timeout])
@pytest.mark.parametrize("call", ["advance_ai_jobs", "get_ai_job"])
def test_one_temporary_failure_does_not_end_the_watch(watchdog, waits, api_watch, call, error):
    reads = [RUNNING, ENDED] if call == "advance_ai_jobs" else [ENDED]
    jobs = FlakyJobs(watchdog, reads, **{call: [error()]})

    stop, info = api_watch.run(jobs)

    assert stop is None and info["status"] == "DONE"
    assert jobs.count("cancel_ai_job") == 0 and waits.asked == [("sleep", 1)]


def test_a_job_that_ended_is_seen_in_the_round_whose_stage_update_failed(watchdog, api_watch):
    jobs = FlakyJobs(watchdog, [RUNNING] * 9 + [ENDED], advance_ai_jobs=failures(10))

    stop, info = api_watch.run(jobs)

    assert stop is None and info["status"] == "DONE" and jobs.count("advance_ai_jobs") == 10


def test_a_round_without_a_failure_starts_the_count_again(watchdog, waits, api_watch):
    jobs = FlakyJobs(watchdog, [RUNNING, ENDED], get_ai_job=[*failures(9), None, *failures(9)])

    stop, info = api_watch.run(jobs)

    assert stop is None and info["status"] == "DONE" and jobs.count("cancel_ai_job") == 0
    assert waits.asked == [*NINE_DELAYS, ("sleep", remote_api.POLL_SEC), *NINE_DELAYS]


@pytest.mark.parametrize("errors, calls", [
    (failures(10), 10), ([ValueError("bad row")], 1), ([AgentError(404, "job_not_found", "Agent Job not found")], 1)],
    ids=["ten_in_a_row", "other_error", "agent_error"])
def test_the_watch_ends_on_the_tenth_failure_in_a_row_or_on_any_other_error(watchdog, waits, api_watch, errors, calls):
    jobs = FlakyJobs(watchdog, [RUNNING], advance_ai_jobs=errors)

    with pytest.raises(type(errors[-1])) as raised:
        api_watch.run(jobs)

    assert raised.value is errors[-1] and jobs.count("advance_ai_jobs") == calls
    assert waits.asked == NINE_DELAYS[:calls - 1]


def test_a_user_cancel_goes_out_while_the_state_is_unreadable_and_is_sent_again(watchdog, api_watch):
    jobs = FlakyJobs(watchdog, [RUNNING], get_ai_job=failures(2), cancel_ai_job=failures(1))

    stop, info = api_watch.run(jobs, cancelled=True)

    assert stop == "cancel" and info["status"] == "CANCELLED" and jobs.count("cancel_ai_job") == 2


def test_a_cancel_that_keeps_failing_waits_between_its_ten_attempts(watchdog, waits, api_watch):
    jobs = FlakyJobs(watchdog, [RUNNING], cancel_ai_job=failures(10))

    with pytest.raises(Exception, match="deadlock detected"):
        api_watch.run(jobs, cancelled=True)

    assert jobs.count("cancel_ai_job") == 10 and waits.asked == NINE_DELAYS


def test_the_time_limit_of_the_call_is_kept_while_the_state_is_unreadable(watchdog, api_watch):
    api_watch.wait_takes = 1000
    jobs = FlakyJobs(watchdog, [RUNNING], get_ai_job=failures(2))

    stop, _info = api_watch.run(jobs)

    assert stop == "deadline" and jobs.count("cancel_ai_job") == 1


@pytest.mark.parametrize("cancel_errors, cancels", [([], 1), (failures(9), 3)], ids=["cancel_sent", "cancel_failing"])
def test_the_wait_for_the_end_after_a_stop_is_limited_from_its_decision_on(watchdog, api_watch, cancel_errors, cancels):
    api_watch.wait_takes = 100
    jobs = FlakyJobs(watchdog, [RUNNING], get_ai_job=failures(9), cancel_ai_job=cancel_errors)

    with pytest.raises(remote_api.RemoteApiError) as raised:
        api_watch.run(jobs, cancelled=True)

    assert raised.value.code == provider_remote.UNCONFIRMED and jobs.count("cancel_ai_job") == cancels


# ── one call without a run record ───────────────────────────────────────────────────────────────

def probe(agent):
    return provider_api.probe_api_completion(
        kind="openai", base_url=BASE, model="m", credential="sk-test-key", prompt="hi", timeout=10,
        handle=rt.ProbeHandle(), post=remote_api.probe_transport(agent["agent_id"], None, None))


@pytest.mark.parametrize("count", [1, 9])
def test_the_answer_is_kept_when_its_retrieval_fails_at_first(pull, api_waits, flaky_queue, count):
    agent, queue = add_agent(), flaky_queue(collect_ai_result=failures(count))
    pull(agent, ok_chat("kept"))

    outcome = probe(agent)

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "kept") and queue.count("collect_ai_result") == count + 1


@pytest.mark.parametrize("call, code", [
    ("collect_ai_result", "remote_result_unavailable: retrieval_failed"),
    ("advance_ai_jobs", "remote_job_watch_failed: watch_failed"),
    ("enqueue_remote_cli", "remote_job_refused: enqueue_failed")])
def test_a_lasting_failure_is_named_to_a_caller_without_a_run(pull, api_waits, flaky_queue, call, code):
    agent, started = add_agent(), threading.Event()
    flaky_queue(**{call: failures(10)})
    pull(agent, starts(started) if call == "advance_ai_jobs" else ok_chat())

    outcome = probe(agent)

    assert (outcome.kind, outcome.detail) == (rt.PROBE_LAUNCH_FAILED, code)


# ── the end of the run ──────────────────────────────────────────────────────────────────────────

ANSWER_CHAIN = {"may_fallback": lambda: True, "retry_without_answer": True}


def run_chain(agent, waits, policy=None):
    """The provider chain of a run whose first connection runs on ``agent`` and whose second one is ``NEXT``."""
    row = register_remote_api(agent)
    run = api_worker_run(cancel_event=waits.event(), responder_startup_policy=policy)
    chain = [remote_api_provider(agent["agent_id"], id=row["id"]), NEXT]
    return rt._svc()._execute_provider_chain(run, chain, "p"), run


def next_called(run):
    return "aip_next" in [entry["provider_id"] for entry in run["fallback_history"]]


def stored_job(run):
    return AgentJobService().get_ai_job(run["remote_job"]["job_id"], run["remote_job"]["attempt_id"])


def test_one_temporary_failure_in_each_call_does_not_end_the_run(pull, api_waits, flaky_queue):
    agent = add_agent()
    queue = flaky_queue(enqueue_remote_cli=[], advance_ai_jobs=failures(1), collect_ai_result=[None, *failures(1)])
    pull(agent, ok_chat("words"))

    started_ok, run = run_chain(agent, api_waits)

    assert started_ok is True and run["last_message"] == "words" and run["fallback_history"] == []
    assert queue.count("enqueue_remote_cli") == run["api_turns_used"] == 3
    assert "remote_final_failure" not in run and not run.get("remote_job_active")


def test_a_lost_watch_of_the_first_call_ends_the_run_without_another_call(api_waits, lost_watch):
    queue = lost_watch()

    started_ok, run = run_chain(add_agent(), api_waits)

    assert started_ok is False and run["remote_final_failure"]["code"] == "remote_job_watch_failed"
    assert queue.count("enqueue_remote_cli") == 1 and queue.count("advance_ai_jobs") == 10 and not next_called(run)
    assert stored_job(run)["status"] == "CANCELLED" and not run.get("remote_job_active")


@pytest.mark.parametrize("policy", [None, ANSWER_CHAIN], ids=["plain_chain", "answer_chain"])
def test_a_lost_watch_of_a_later_call_is_a_failure_of_the_run(pull, api_waits, lost_watch, policy):
    agent, started = add_agent(), threading.Event()
    pull(agent, in_turn(ok_chat("first words"), starts(started)))
    queue = lost_watch(2, when=started.is_set)

    started_ok, run = run_chain(agent, api_waits, policy)

    assert started_ok is False and not next_called(run) and queue.count("enqueue_remote_cli") == 2
    assert run["fallback_history"][-1]["reason"] == "spawn_failed"
    assert run["fallback_history"][-1]["remote_final"]["code"] == "remote_job_watch_failed"
    assert run["api_turns_used"] == 2 and run["last_message_received"] is True
    rt._svc()._classify_end_reason(run, started_ok)
    assert run["end_reason"] == "all_providers_failed" and run["remote_job_active"] is True


@pytest.mark.parametrize("cancel_errors", [[], failures(1)], ids=["cancel_sent", "cancel_failed"])
def test_a_job_that_may_still_run_keeps_the_run_alive_until_the_supervisor_sees_its_end(
        pull, watchdog, api_waits, lost_watch, cancel_errors):
    agent, started = add_agent(), threading.Event()
    worker = pull(agent, starts(started))
    lost_watch(when=started.is_set, cancel_ai_job=cancel_errors)

    started_ok, run = run_chain(agent, api_waits, ANSWER_CHAIN)

    assert started_ok is False and not next_called(run)
    assert run["remote_job_active"] is True and terminal.provider_stopped(run) is False
    watchdog.runs[run["run_id"]] = run
    remote_supervisor._settle_in_process(AgentJobService())
    assert run["remote_job_active"] is True and stored_job(run)["cancel_requested"]
    worker.report(worker.received[0], "CANCELLED")
    remote_supervisor._settle_in_process(AgentJobService())
    assert run["remote_job_active"] is False and terminal.provider_stopped(run) is True


def test_an_answer_chain_goes_on_once_the_lost_job_is_known_to_have_ended(api_waits, lost_watch):
    lost_watch()

    _started_ok, run = run_chain(add_agent(), api_waits, ANSWER_CHAIN)

    assert stored_job(run)["status"] == "CANCELLED" and not run.get("remote_job_active") and next_called(run)


def test_a_connection_error_under_a_lost_watch_does_not_start_the_call_again(api_waits, lost_watch):
    queue = lost_watch(error=lambda: ConnectionResetError("reset by peer"))

    started_ok, run = run_chain(add_agent(), api_waits)

    assert started_ok is False and run["remote_final_failure"]["code"] == "remote_job_watch_failed"
    assert queue.count("enqueue_remote_cli") == 1 and "startup_retry_count" not in run and not next_called(run)


def test_a_job_that_could_not_be_stored_ends_the_run(watchdog, api_waits, flaky_queue):
    flaky_queue(enqueue_remote_cli=failures(1))

    started_ok, run = run_chain(add_agent(), api_waits)

    final = run["remote_final_failure"]
    assert started_ok is False and (final["code"], final["reason"]) == ("remote_job_refused", "enqueue_failed")
    assert final["job_id"] and not next_called(run)
    # No row can tell that nothing runs: the next supervisor pass does.
    assert run["remote_job_active"] is True
    watchdog.runs[run["run_id"]] = run
    remote_supervisor._settle_in_process(AgentJobService())
    assert run["remote_job_active"] is False


def with_causes(error):
    """The text of ``error`` and of all under it: the server log table stores these even past a ``from None``."""
    texts = []
    while error is not None:
        texts.append(f"{type(error).__name__}: {error}")
        error = error.__cause__ or error.__context__
    return "\n".join(texts)


def test_a_refused_job_leaves_neither_the_key_nor_the_prompt_in_the_log(api_waits, flaky_queue, caplog):
    headers, body = {"Authorization": "Bearer sk-row-key-0001"}, {"messages": "words of the prompt"}
    content = remote_api.curl_config(BASE, headers, body, 10, "nonce")
    assert "sk-row-key-0001" in content and "words of the prompt" in content
    flaky_queue(enqueue_remote_cli=[row_refused(content)], cancel_ai_job=failures(1), get_ai_job=failures(1))
    run = api_worker_run(cancel_event=api_waits.event())
    post = remote_api.run_transport(remote_api_provider(add_agent()["agent_id"]), run)

    with caplog.at_level(logging.WARNING), pytest.raises(remote_api.RemoteApiError) as raised:
        post(BASE, headers, body, 10)

    logged = "\n".join([caplog.text, *(with_causes(entry.exc_info[1]) for entry in caplog.records if entry.exc_info)])
    # The failed cancel and the failed state read are logged after the refusal, with their own errors.
    assert "cancel request deferred" in logged and "state unreadable" in logged and "deadlock detected" in logged
    assert run["remote_job"]["job_id"] in logged and "RowRefusedError" in logged and "23514" in logged
    for text in (logged, with_causes(raised.value), str(run["remote_final_failure"])):
        assert "sk-row-key-0001" not in text and "words of the prompt" not in text


def test_a_job_stored_without_an_answer_is_cancelled(api_waits, enqueue_answer_lost):
    started_ok, run = run_chain(add_agent(), api_waits)

    assert started_ok is False and run["remote_final_failure"]["code"] == "remote_job_refused"
    assert stored_job(run)["status"] == "CANCELLED" and stored_job(run)["scrubbed_at"]
    assert not next_called(run) and not run.get("remote_job_active")


def test_a_call_that_fails_before_its_job_is_not_judged_by_the_job_of_an_earlier_call(pull, api_waits, flaky_queue):
    agent, unreadable = add_agent(), threading.Event()
    worker = pull(agent, ok_chat())
    run = api_worker_run(cancel_event=api_waits.event())
    post = remote_api.run_transport(remote_api_provider(agent["agent_id"]), run)

    def reads():
        while True:
            yield deadlock() if unreadable.is_set() else None

    flaky_queue(get_ai_job=reads())
    post(BASE, {}, {}, 10)
    earlier = run["remote_job"]["job_id"]
    worker.stop_event.set()
    worker.join(5)
    AgentService().patch(agent["agent_id"], {"enabled": False})
    unreadable.set()
    with pytest.raises(remote_api.RemoteApiError):
        post(BASE, {}, {}, 10)

    assert run["remote_final_failure"]["reason"] == "agent_disabled" and run["remote_job"]["job_id"] == earlier
    assert not run.get("remote_job_active")
