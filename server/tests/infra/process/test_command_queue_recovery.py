"""Restart recovery and the wait limit of the command queue (``maintain``).

A running request belongs to its worker's claim until ``lease_until``. When the lease lapsed:
owner server alive -> kept; owner not provable -> held (reason noted); owner dead or this
server without a worker -> fenced, then: no spawn stamp -> back to the queue (a cancel asked ->
cancelled); spawn stamped -> ended failed(command_interrupted), never run again.
"""
import os
import sys

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.delivery.report.self_check import proof
from flowgate.infra.process import command_limits, command_queue, command_runs
from testkit.fakes import infra_db
from testkit.fakes.infra_process import command_settings, held, provable_tree  # noqa: F401
from testkit.seed import infra_process as seed

pytestmark = pytest.mark.skipif(not (sys.platform.startswith("linux") and os.path.isdir("/proc")),
                                reason="a dead server and an empty process tree are proved from /proc")

NOTHING = {"requeued": 0, "ended": 0, "held": 0, "kept": 0, "expired": 0}
INTERRUPTED = command_queue.INTERRUPTED


def row_of(row):
    return command_runs.get(row["run_id"])


def stamp_spawn(row, claim):
    assert command_runs.mark_spawn_started(row["run_id"], claim, "posix_supervisor", proof.owner_marker(row["run_id"]))


# -- lapsed claims: owner server x spawn stamp -> decision -----------------------------------------

@pytest.mark.parametrize("kind, stamped, decision, status, error_code", [
    ("dead", False, "requeued", "queued", None),
    ("this", False, "requeued", "queued", None),
    ("dead", True, "ended", "failed", INTERRUPTED),
    ("this", True, "ended", "failed", INTERRUPTED),
    ("live", False, "kept", "running", None),
    ("live", True, "kept", "running", None),
    ("foreign", False, "held", "running", None),
    ("foreign", True, "held", "running", None),
    ("unknown", False, "held", "running", None),
])
def test_lapsed_claim_is_settled_by_its_owner_server_and_its_spawn_stamp(store, provable_tree, tmp_path, kind, stamped,
                                                                         decision, status, error_code):
    claim = seed.owner(kind)
    row = seed.claimed_run("ai", claim, tmp_path)
    if stamped:
        stamp_spawn(row, claim)
    out = command_queue.maintain()
    assert out[decision] == 1 and sum(out.values()) == 1
    after = row_of(row)
    assert (after["status"], after["error_code"]) == (status, error_code)
    if decision == "requeued":
        assert (after["lease_owner"], after["started_at"], after["requeue_count"]) == (None, None, 1)
    elif decision == "ended":
        assert after["requeue_count"] == 0 and after["finished_at"] and after["lease_until"] is None
    else:
        assert after["lease_owner"] == claim and after["requeue_count"] == 0
        assert after["recovery_reason"] == (proof.OWNER_SERVER_UNPROVEN if decision == "held" else None)


def test_request_whose_worker_died_before_its_spawn_runs_again_after_the_restart(store, tmp_path):
    row = seed.claimed_run("ai", seed.owner("dead"), tmp_path, argv=seed.python_argv("print('again')"),
                           timeout_seconds=30)
    assert command_queue.maintain()["requeued"] == 1
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert (done["status"], done["requeue_count"]) == ("completed", 1) and "again" in done["stdout_tail"]


def test_request_queued_before_a_restart_is_started_by_the_new_controller(store, tmp_path):
    row = command_queue.enqueue("ai", seed.python_argv("print('late')"), tmp_path, timeout_seconds=30)
    command_queue.shutdown()
    command_queue.start()
    try:
        done = command_queue.wait(row["run_id"], timeout_sec=30)
    finally:
        command_queue.shutdown()
    assert done["status"] == "completed" and "late" in done["stdout_tail"]


def test_stamped_request_is_not_queued_or_started_again(store, provable_tree, tmp_path):
    claim = seed.owner("dead")
    row = seed.claimed_run("ai", claim, tmp_path)
    stamp_spawn(row, claim)
    assert command_queue.maintain()["ended"] == 1
    assert command_queue.dispatch_once() == 0 and command_queue.maintain() == NOTHING
    assert (row_of(row)["status"], row_of(row)["requeue_count"]) == ("failed", 0)


@pytest.mark.parametrize("stamped", [False, True])
def test_cancel_asked_before_recovery_ends_the_request_cancelled(store, provable_tree, tmp_path, stamped):
    claim = seed.owner("dead")
    row = seed.claimed_run("ai", claim, tmp_path)
    if stamped:
        stamp_spawn(row, claim)
    assert command_queue.cancel(row["run_id"])["cancel_requested"] is True
    out = command_queue.maintain()
    assert (out["ended"], out["requeued"]) == (1, 0)
    after = row_of(row)
    assert (after["status"], after["error_code"], after["requeue_count"]) == (
        "cancelled", command_queue.CANCELLED, 0)


# -- lease timing (fake clock) ---------------------------------------------------------------------

@pytest.mark.parametrize("seconds, requeued", [(30, 0), (60, 0), (61, 1)])
def test_claim_is_recovered_only_after_its_lease_lapsed(store, clock, tmp_path, seconds, requeued):
    row = seed.claimed_run("ai", seed.owner("dead"), tmp_path, lease_offset=60)
    clock.advance(seconds)
    assert command_queue.maintain() == {**NOTHING, "requeued": requeued}
    assert row_of(row)["status"] == ("queued" if requeued else "running")


def test_requeue_keeps_the_order_and_restarts_the_wait(store, clock, tmp_path):
    row = seed.claimed_run("ai", seed.owner("dead"), tmp_path, lease_offset=60)
    clock.advance(command_queue.LEASE_SEC + 1)
    assert command_queue.maintain()["requeued"] == 1
    after = row_of(row)
    assert after["queue_order"] == row["queue_order"]
    assert after["enqueued_at"] == clock.now_iso() != row["enqueued_at"]
    clock.advance(command_limits.wait_limit_sec() - 1)
    assert command_queue.maintain()["expired"] == 0
    clock.advance(2)
    assert command_queue.maintain()["expired"] == 1 and row_of(row)["error_code"] == command_queue.WAIT_EXPIRED


def test_lapsed_claim_of_a_worker_that_still_runs_is_kept(store, clock, held):
    row = held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    claim = row_of(row)["lease_owner"]
    clock.advance(command_queue.LEASE_SEC + 60)
    assert command_queue.maintain() == {**NOTHING, "kept": 1}
    assert (row_of(row)["status"], row_of(row)["lease_owner"]) == ("running", claim)
    held.release()
    assert command_queue.wait(row["run_id"], timeout_sec=30)["status"] == "completed"


# -- held claims and unfinished recoveries ----------------------------------------------------------

def test_held_claim_is_recovered_once_its_server_is_proved_dead(store, tmp_path):
    row = seed.claimed_run("ai", "inst_late#w1", tmp_path)
    assert command_queue.maintain() == {**NOTHING, "held": 1}
    assert row_of(row)["recovery_reason"] == proof.OWNER_SERVER_UNPROVEN
    seed.register_dead_instance("inst_late")
    assert command_queue.maintain() == {**NOTHING, "requeued": 1}
    after = row_of(row)
    assert (after["status"], after["recovery_reason"]) == ("queued", None)


def test_recovery_interrupted_after_the_fence_is_finished_by_the_next_pass(store, tmp_path):
    claim = seed.owner("dead")
    row = seed.claimed_run("ai", claim, tmp_path)
    assert command_runs.fence(row["run_id"], claim)["lease_owner"] == command_runs.RECOVERING_PREFIX + claim
    assert command_queue.maintain() == {**NOTHING, "requeued": 1}
    assert row_of(row)["status"] == "queued"


def test_fence_takes_over_a_lapsed_claim_and_locks_the_old_worker_out(store, tmp_path):
    row = seed.claimed_run("ai", "worker#1", tmp_path, lease_offset=600)
    assert command_runs.fence(row["run_id"], "worker#1") is None
    fenced = command_runs.fence(row["run_id"], "worker#1", lapsed_only=False)
    assert fenced["lease_owner"] == "recovering:worker#1" and fenced["status"] == "running"
    assert command_runs.fence(row["run_id"], fenced["lease_owner"])["lease_owner"] == fenced["lease_owner"]
    assert not command_runs.mark_spawn_started(row["run_id"], "worker#1", "posix_supervisor", "{}")
    assert not command_runs.record_process(row["run_id"], "worker#1", {"target_pid": 1})
    assert command_runs.renew(row["run_id"], "worker#1", command_runs.stamp(60)) is None
    assert command_runs.finish(row["run_id"], "worker#1", command_runs.COMPLETED) is None
    assert row_of(row)["status"] == "running"


def test_repeated_writes_of_a_live_claim_are_not_taken_for_a_lost_one(store, tmp_path):
    row = seed.claimed_run("ai", "worker#1", tmp_path)
    until = command_runs.stamp(60)
    process = {"supervisor_pid": 11, "supervisor_start_identity": "s1"}
    with infra_db.mysql_rules(store):
        for _repeat in range(2):
            assert command_runs.renew(row["run_id"], "worker#1", until) == {"cancel_requested": False}
            assert command_runs.record_process(row["run_id"], "worker#1", process)
        assert [command_runs.request_cancel(row["run_id"]) for _repeat in range(2)] == [True, True]
        assert command_runs.renew(row["run_id"], "worker#1", until) == {"cancel_requested": True}
        assert command_runs.renew(row["run_id"], "worker#2", until) is None
        assert not command_runs.record_process(row["run_id"], "worker#2", process)


@pytest.mark.parametrize("stamped, cancel_asked, requeued, ended_as", [
    (False, False, True, None),
    (True, False, False, ("failed", INTERRUPTED)),
    (False, True, False, ("cancelled", command_queue.CANCELLED)),
    (True, True, False, ("cancelled", command_queue.CANCELLED)),
])
def test_recovered_run_returns_to_the_queue_only_if_nothing_ran_and_no_cancel_was_asked(
        store, tmp_path, stamped, cancel_asked, requeued, ended_as):
    row = seed.claimed_run("ai", "worker#1", tmp_path)
    if stamped:
        stamp_spawn(row, "worker#1")
    if cancel_asked:
        assert command_runs.request_cancel(row["run_id"])
    fenced = command_runs.fence(row["run_id"], "worker#1")["lease_owner"]
    assert (command_runs.requeue(row["run_id"], fenced) is not None) is requeued
    if ended_as:
        ended = command_runs.finish_recovered(row["run_id"], fenced, INTERRUPTED, command_queue.CANCELLED)
        assert (ended["status"], ended["error_code"]) == ended_as


# -- wait limit ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra, expired", [(0, 0), (1, 1)])
def test_waiting_request_fails_only_after_the_wait_limit(store, clock, tmp_path, extra, expired):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    clock.advance(command_limits.wait_limit_sec() + extra)
    assert command_queue.maintain() == {**NOTHING, "expired": expired}
    after = row_of(row)
    if expired:
        assert (after["status"], after["error_code"]) == ("failed", command_queue.WAIT_EXPIRED)
        assert after["finished_at"] and command_queue.dispatch_once() == 0
    else:
        assert after["status"] == "queued"


def test_saved_wait_limit_applies_to_the_older_request_only(store, clock, command_settings, tmp_path):
    command_settings(wait_sec=60)
    old = command_queue.enqueue("ai", ["x"], tmp_path)
    clock.advance(40)
    young = command_queue.enqueue("ai", ["x"], tmp_path)
    clock.advance(30)
    assert command_queue.maintain() == {**NOTHING, "expired": 1}
    assert (row_of(old)["error_code"], row_of(young)["status"]) == (command_queue.WAIT_EXPIRED, "queued")


def test_pass_over_an_empty_queue_changes_nothing(store):
    assert command_queue.maintain() == NOTHING
