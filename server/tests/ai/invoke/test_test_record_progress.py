"""A test_run card AI's own evidence upload / result record is progress of its run.

Neither request moves the no-progress watchdog's document or source signal, so
``runtime.note_test_record_progress`` credits it directly: only a success, only the worker token
bound to that test_run hop of that TS, under the signal name ``test_record``.
"""
import threading

import pytest
from fastapi.responses import JSONResponse

from flowgate.ai.invoke.engine import runtime
from flowgate.delivery.verify.runs import routes
from testkit.fakes.ai_watchdog import RemoteJobs, watchdog  # noqa: F401 -- fixture

TOKEN = {"token_id": "tok-1", "action_scope": "test_run", "doc_ref": "TS-1", "group_id": "g"}


@pytest.fixture
def run(watchdog):
    record = {"run_id": "r-1", "status": "running", "group_id": "g", "action_scope": "test_run",
              "doc_ref": "TS-1", "token_id": "tok-1", "stall_anchor_mono": 0.0,
              "stall_basis": "attempt_start", "progress_observations": 0}
    watchdog.runs[record["run_id"]] = record
    return record


def test_success_moves_the_no_progress_window_under_its_own_name(run):
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "evidence") is True
    assert run["stall_anchor_mono"] == 500.0
    assert run["last_progress_signal"] == run["stall_basis"] == "test_record"
    assert run["last_test_record_progress"]["record"] == "evidence"
    assert run["progress_observations"] == 1


@pytest.mark.parametrize("token, ts_id", [
    (dict(TOKEN, _is_user_jwt=True), "TS-1"),
    (dict(TOKEN, action_scope="edit"), "TS-1"),
    (dict(TOKEN, action_scope="chat"), "TS-1"),
    (dict(TOKEN, token_id="tok-other"), "TS-1"),
    (TOKEN, "TS-2"),
])
def test_only_the_bound_test_run_token_is_credited(run, token, ts_id):
    assert runtime.note_test_record_progress(token, ts_id, "results") is False
    assert run["stall_anchor_mono"] == 0.0 and run["stall_basis"] == "attempt_start"


def test_a_finished_run_or_a_moved_hop_is_not_credited(run):
    run["register_context"] = {"action": "edit", "doc": "TS-1"}
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is False
    del run["register_context"]
    run["status"] = "finished"
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is False
    assert run["progress_observations"] == 0


def test_route_credits_success_only_and_returns_the_response_untouched(run):
    for status in (403, 409, 422, 500):
        refused = JSONResponse(status_code=status, content={})
        assert routes._note_test_record(TOKEN, "TS-1", "results", refused) is refused
    assert run["progress_observations"] == 0
    saved = JSONResponse(status_code=201, content={})
    assert routes._note_test_record(TOKEN, "TS-1", "results", saved) is saved
    uploaded = {"ok": True}
    assert routes._note_test_record(TOKEN, "TS-1", "evidence", uploaded) is uploaded
    assert run["progress_observations"] == 2


@pytest.fixture
def stalled_run(run):
    run.update(timeout_sec=100, started_mono=0.0, watchdog_kill=None)
    return run


def _blocked_until_released(target):
    """Run *target* on a thread while the progress lock is held; prove it waits for it."""
    result = {}
    lock = runtime.progress_window_lock()
    lock.acquire()
    try:
        worker = threading.Thread(target=lambda: result.update(value=target()), daemon=True)
        worker.start()
        worker.join(0.2)
        assert worker.is_alive(), "the verdict must wait for the progress record's lock"
        return lock, worker, result
    except BaseException:
        lock.release()
        raise


def test_cli_claim_rereads_the_anchor_a_record_moved_after_the_tick(stalled_run, watchdog):
    run = stalled_run
    assert runtime.no_progress_due(run, 500.0)            # the tick's (now stale) verdict
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True
    assert watchdog.claim(run) is False
    assert run["watchdog_kill"] is None and not run.get("timed_out") and watchdog.kills == []


def test_cli_claim_waits_for_the_record_lock_and_sees_its_anchor(stalled_run, watchdog):
    run = stalled_run
    lock, worker, result = _blocked_until_released(lambda: watchdog.claim(run))
    run["stall_anchor_mono"] = 500.0                      # what the record writes under that lock
    lock.release()
    worker.join(2)
    assert result["value"] is False and run["watchdog_kill"] is None and watchdog.kills == []


def test_cli_claim_without_a_record_still_ends_the_stalled_run(stalled_run, watchdog):
    run = stalled_run
    assert watchdog.claim(run) is True
    assert run["watchdog_kill"]["kind"] == "no_progress" and run["timed_out"] is True
    assert watchdog.kills == [watchdog.process]
    # a record arriving after the verdict credits nothing and leaves the verdict's anchor alone
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "evidence") is False
    assert run["stall_anchor_mono"] == 0.0 and run["progress_observations"] == 0


def test_cli_watchdog_keeps_watching_after_losing_the_claim_to_a_record(stalled_run, watchdog):
    def record_results():
        assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True

    assert watchdog.watch_cli(stalled_run, before_first_claim=record_results, next_tick=650.0) == "no_progress"
    assert watchdog.claims == [500.0, 650.0]
    assert watchdog.kills == [watchdog.process]
    kill = stalled_run["watchdog_kill"]
    assert kill["stalled_sec"] == 150
    assert kill["progress_evidence"]["test_record"]["record"] == "results"
    assert kill["progress_evidence"]["stall_basis"] == "test_record"


def test_remote_stale_stalled_verdict_does_not_cancel_after_a_record(stalled_run, watchdog):
    def record_evidence():
        assert runtime.note_test_record_progress(TOKEN, "TS-1", "evidence") is True

    jobs, info = RemoteJobs(watchdog, "DONE"), {}
    result = watchdog.watch_remote(stalled_run, jobs, info, before_confirm=record_evidence)
    assert result["status"] == "DONE"
    assert stalled_run["progress_observations"] == 1
    assert jobs.cancelled == [] and "cancel_reason" not in info
    assert stalled_run["watchdog_kill"] is None and not stalled_run.get("timed_out")


def test_remote_stalled_verdict_without_a_record_still_cancels(stalled_run, watchdog):
    jobs, info = RemoteJobs(watchdog, "CANCELLED"), {}
    result = watchdog.watch_remote(stalled_run, jobs, info)
    assert result["status"] == "CANCELLED"
    assert jobs.cancelled == ["job-1"] and info["cancel_reason"] == "no_progress"
    assert stalled_run["watchdog_kill"]["kind"] == "no_progress"
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is False


def test_remote_confirm_waits_for_the_record_lock_and_sees_its_anchor(stalled_run, watchdog):
    run = stalled_run
    lock, worker, result = _blocked_until_released(lambda: watchdog.confirm_remote(run))
    run["stall_anchor_mono"] = 500.0
    lock.release()
    worker.join(2)
    assert result["value"] is False and run["watchdog_kill"] is None


def test_watchdog_progress_never_moves_the_anchor_backwards(stalled_run, watchdog):
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True
    watchdog.now = 490.0  # The document sample started before the progress record arrived.
    watchdog.document_seq = 2
    assert watchdog.remote_sample(stalled_run, previous_seq=1) is False
    assert stalled_run["last_progress_signal"] == "document"
    assert stalled_run["stall_anchor_mono"] == 500.0
