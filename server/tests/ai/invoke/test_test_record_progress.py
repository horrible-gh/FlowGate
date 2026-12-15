"""A test_run card AI's own evidence upload / result record is progress of its run.

Neither request moves the no-progress watchdog's document or source signal, so
``runtime.note_test_record_progress`` credits it directly: only a success, only the worker token
bound to that test_run hop of that TS, under the signal name ``test_record``.
"""
import threading

import pytest
from fastapi.responses import JSONResponse

from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.invoke.engine import runtime
from flowgate.ai.invoke.engine.providers import cli, remote
from flowgate.delivery.verify.runs import routes

TOKEN = {"token_id": "tok-1", "action_scope": "test_run", "doc_ref": "TS-1", "group_id": "g"}


@pytest.fixture
def run(monkeypatch):
    record = {"run_id": "r-1", "status": "running", "group_id": "g", "action_scope": "test_run",
              "doc_ref": "TS-1", "token_id": "tok-1", "stall_anchor_mono": 0.0,
              "stall_basis": "attempt_start", "progress_observations": 0}
    monkeypatch.setattr(ai_invoke_service, "_runs", {"r-1": record})
    monkeypatch.setattr(ai_invoke_service, "_now_mono", lambda: 500.0)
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


# ── The record vs. the no-progress verdict: one lock, latest anchor ──────────────
#
# The watchdog reads the anchor, decides "stalled", then claims the stop. A record can
# land in between. These pin that the claim re-reads the anchor under the lock the record
# takes, so a record that landed first always wins, and one that lands after a verdict
# credits nothing.


class _LiveProc:
    def poll(self):
        return None


@pytest.fixture
def stalled_run(run, monkeypatch):
    run.update(timeout_sec=100, started_mono=0.0, watchdog_kill=None)
    kills = []
    monkeypatch.setattr(cli.process_runner, "kill_process_tree", lambda proc: kills.append(proc))
    run["_kills"] = kills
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


def test_cli_claim_rereads_the_anchor_a_record_moved_after_the_tick(stalled_run):
    run = stalled_run
    assert runtime.no_progress_due(run, 500.0)            # the tick's (now stale) verdict
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True
    assert cli._claim_watchdog_kill(run, _LiveProc(), threading.Event(), "no_progress", 500.0) is False
    assert run["watchdog_kill"] is None and not run.get("timed_out") and run["_kills"] == []


def test_cli_claim_waits_for_the_record_lock_and_sees_its_anchor(stalled_run):
    run = stalled_run
    lock, worker, result = _blocked_until_released(
        lambda: cli._claim_watchdog_kill(run, _LiveProc(), threading.Event(), "no_progress", 500.0))
    run["stall_anchor_mono"] = 500.0                      # what the record writes under that lock
    lock.release()
    worker.join(2)
    assert result["value"] is False and run["watchdog_kill"] is None and run["_kills"] == []


def test_cli_claim_without_a_record_still_ends_the_stalled_run(stalled_run):
    run = stalled_run
    assert cli._claim_watchdog_kill(run, _LiveProc(), threading.Event(), "no_progress", 500.0) is True
    assert run["watchdog_kill"]["kind"] == "no_progress" and run["timed_out"] is True
    assert len(run["_kills"]) == 1
    # a record arriving after the verdict credits nothing and leaves the verdict's anchor alone
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "evidence") is False
    assert run["stall_anchor_mono"] == 0.0 and run["progress_observations"] == 0


def test_cli_watchdog_keeps_watching_after_losing_the_claim_to_a_record(stalled_run, monkeypatch):
    run = stalled_run
    clock = {"t": 500.0}
    monkeypatch.setattr(ai_invoke_service, "_now_mono", lambda: clock["t"])
    monkeypatch.setattr(cli.selfcheck_progress, "poll", lambda run, at: False)
    monkeypatch.setattr(cli.oracle, "_observe_group_max_seq", lambda run: 1)
    monkeypatch.setattr(cli.process_runner, "process_tree_snapshot", lambda proc: None)
    real_claim, claims = cli._claim_watchdog_kill, []

    def claim(run_, proc, stop_event, kind, now):
        claims.append(now)
        if len(claims) == 1:                              # the record lands between tick and claim
            assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True
            won = real_claim(run_, proc, stop_event, kind, now)
            clock["t"] = 650.0                            # then nothing more happens
            return won
        return real_claim(run_, proc, stop_event, kind, now)

    monkeypatch.setattr(cli, "_claim_watchdog_kill", claim)
    stop_event = threading.Event()
    assert cli._progress_watchdog_loop(run, _LiveProc(), stop_event, interval=0.001) == "no_progress"
    assert claims == [500.0, 650.0]
    kill = run["watchdog_kill"]
    assert kill["stalled_sec"] == 150                     # measured from the record's anchor
    assert kill["progress_evidence"]["test_record"]["record"] == "results"
    assert kill["progress_evidence"]["stall_basis"] == "test_record"


class _FakeJobs:
    def __init__(self, statuses):
        self.statuses, self.cancelled = list(statuses), []

    def advance_ai_jobs(self):
        pass

    def get_ai_job(self, job_id, attempt_id):
        return {"status": self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]}

    def cancel_ai_job(self, job_id, attempt_id):
        self.cancelled.append(job_id)


def _stale_stalled(record_lands):
    def stalled(self, status):
        if record_lands:                                  # after the anchor was read, before the verdict
            assert runtime.note_test_record_progress(TOKEN, "TS-1", "evidence") is True
        return True
    return stalled


def test_remote_stale_stalled_verdict_does_not_cancel_after_a_record(stalled_run, monkeypatch):
    run = stalled_run
    run["cancel_event"] = threading.Event()
    monkeypatch.setattr(remote, "REMOTE_POLL_SEC", 0.001)
    monkeypatch.setattr(remote._RemoteProgress, "stalled", _stale_stalled(True))
    jobs, info = _FakeJobs(["STARTED", "DONE"]), {}
    assert remote._watch(jobs, run, "job-1", "att-1", info)["status"] == "DONE"
    assert jobs.cancelled == [] and "cancel_reason" not in info
    assert run["watchdog_kill"] is None and not run.get("timed_out")


def test_remote_stalled_verdict_without_a_record_still_cancels(stalled_run, monkeypatch):
    run = stalled_run
    run["cancel_event"] = threading.Event()
    monkeypatch.setattr(remote, "REMOTE_POLL_SEC", 0.001)
    monkeypatch.setattr(remote._RemoteProgress, "stalled", _stale_stalled(False))
    jobs, info = _FakeJobs(["STARTED", "CANCELLED"]), {}
    remote._watch(jobs, run, "job-1", "att-1", info)
    assert jobs.cancelled == ["job-1"] and info["cancel_reason"] == "no_progress"
    assert run["watchdog_kill"]["kind"] == "no_progress"
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is False


def test_remote_confirm_waits_for_the_record_lock_and_sees_its_anchor(stalled_run):
    run = stalled_run
    lock, worker, result = _blocked_until_released(lambda: remote._confirm_no_progress(run))
    run["stall_anchor_mono"] = 500.0
    lock.release()
    worker.join(2)
    assert result["value"] is False and run["watchdog_kill"] is None


def test_watchdog_progress_never_moves_the_anchor_backwards(stalled_run, monkeypatch):
    run = stalled_run
    assert runtime.note_test_record_progress(TOKEN, "TS-1", "results") is True   # anchor 500
    monkeypatch.setattr(ai_invoke_service, "_now_mono", lambda: 490.0)        # tick read earlier
    progress = remote._RemoteProgress(run)
    progress.started, progress.next_sample, progress.doc_mark = True, 0.0, 1
    monkeypatch.setattr(cli.oracle, "_observe_group_max_seq", lambda run: 2)   # a document landed
    assert progress.stalled("STARTED") is False
    assert run["stall_anchor_mono"] == 500.0
