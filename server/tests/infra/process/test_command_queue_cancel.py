"""Cancelling and force-ending requests of the command queue, by the state they are in.

| state     | cancel                              | force_end                      | cancel_source               |
| queued    | cancelled at once (command_cancelled) | cancelled (command_force_ended) | cancelled                   |
| running   | asked; its worker ends it cancelled | cancelled now, claim fenced    | asked; ended now if its server is proved dead |
| finished  | row returned unchanged              | row returned unchanged         | not listed                  |
| unknown   | None                                | None                           | []                          |
"""
import os
import sys
import threading

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.infra.process import command_queue, command_runs
from testkit import wait
from testkit.fakes.infra_process import command_start, held  # noqa: F401
from testkit.seed import infra_process as seed

LINUX = pytest.mark.skipif(not (sys.platform.startswith("linux") and os.path.isdir("/proc")),
                           reason="a dead server is proved from /proc")


def row_of(row):
    return command_runs.get(row["run_id"])


# -- cancel ---------------------------------------------------------------------------------------

def test_waiting_request_is_cancelled_at_once_and_never_starts(store, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    ended = command_queue.cancel(row["run_id"])
    assert (ended["status"], ended["error_code"], ended["cancel_requested"]) == (
        "cancelled", command_queue.CANCELLED, True)
    assert ended["finished_at"] and command_queue.dispatch_once() == 0


def test_running_request_is_only_asked_to_stop(store, tmp_path):
    row = seed.claimed_run("ai", "worker#1", tmp_path, lease_offset=600)
    asked = command_queue.cancel(row["run_id"])
    assert (asked["status"], asked["cancel_requested"], asked["error_code"]) == ("running", True, None)
    assert asked["lease_owner"] == "worker#1"


@pytest.mark.parametrize("how", ["completed", "failed", "cancelled"])
def test_finished_request_is_returned_unchanged_by_a_cancel(store, tmp_path, how):
    row = seed.claimed_run("ai", "worker#1", tmp_path, lease_offset=600)
    if how == "completed":
        command_runs.finish(row["run_id"], "worker#1", command_runs.COMPLETED, exit_code=0)
    elif how == "failed":
        command_runs.finish(row["run_id"], "worker#1", command_runs.FAILED, error_code=command_queue.TIMED_OUT)
    else:
        command_queue.force_end("ai", row["run_id"])
    before = row_of(row)
    assert before["status"] == how
    assert command_queue.cancel(row["run_id"]) == before
    assert row_of(row) == before


def test_cancel_of_an_unknown_request_returns_nothing(store):
    assert command_queue.cancel("cr_missing") is None


def test_cancelled_request_is_cancelled_once(store, tmp_path):
    row = command_queue.enqueue("ai", ["x"], tmp_path)
    first = command_queue.cancel(row["run_id"])
    assert command_queue.cancel(row["run_id"]) == first


def test_cancel_asked_of_a_running_command_is_honoured_when_its_process_ends(store, held):
    row = held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    wait.until(lambda: row_of(row)["target_pid"], timeout=15, message="the command was not started")
    asked = command_queue.cancel(row["run_id"])
    assert (asked["status"], asked["cancel_requested"]) == ("running", True)
    held.release()
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert (done["status"], done["error_code"]) == ("cancelled", command_queue.CANCELLED)


def test_cancel_stops_a_running_command_that_would_not_end_by_itself(store, held):
    # The stop reaches the process at once, not on the worker's next lease renewal (LEASE_SEC / 3 = 20 s).
    row = held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    wait.until(lambda: row_of(row)["target_pid"], timeout=15, message="the command was not started")
    command_queue.cancel(row["run_id"])
    done = command_queue.wait(row["run_id"], timeout_sec=10)
    assert (done["status"], done["error_code"]) == ("cancelled", command_queue.CANCELLED)
    assert not held.gate.exists()


def test_cancel_asked_on_another_server_stops_the_command_before_the_next_lease_renewal(store, held):
    # Another server has no event of this worker: all its cancel leaves is the request on the row.
    row = held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    wait.until(lambda: row_of(row)["target_pid"], timeout=15, message="the command was not started")
    assert command_runs.request_cancel(row["run_id"])
    done = command_queue.wait(row["run_id"], timeout_sec=10)
    assert (done["status"], done["error_code"]) == ("cancelled", command_queue.CANCELLED)
    assert not held.gate.exists()


def test_command_cancelled_after_its_claim_and_before_its_process_is_never_run(store, tmp_path):
    # The worker builds the env between its claim and the process: the cancel lands there.
    def cancelled_meanwhile(_arg):
        assert command_runs.request_cancel(row["run_id"])
        return dict(os.environ)

    command_queue.register_env("cancelled_meanwhile", cancelled_meanwhile)
    row = command_queue.enqueue("card", seed.python_argv("open('ran.txt', 'w').close()"), tmp_path,
                                env_ref="cancelled_meanwhile", timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert (done["status"], done["error_code"], done["target_pid"]) == ("cancelled", command_queue.CANCELLED, None)
    assert not (tmp_path / "ran.txt").exists()


def test_command_cancelled_after_its_spawn_stamp_and_before_its_start_is_never_run(store, tmp_path, command_start):
    # The stamp's own look for a cancel has passed: only the look under the row's lock can still see this one.
    command_start.after_stamp = command_queue.cancel
    row = command_queue.enqueue("card", seed.python_argv("open('ran.txt', 'w').close()"), tmp_path, timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert (done["status"], done["error_code"], done["target_pid"]) == ("cancelled", command_queue.CANCELLED, None)
    assert done["spawn_started_at"] and not (tmp_path / "ran.txt").exists()


def test_cancel_asked_while_the_command_is_being_started_waits_for_the_start_and_ends_it(store, held, command_start):
    waited = []

    def cancel_meanwhile(run_id):
        cancelling = threading.Thread(target=command_queue.cancel, args=(run_id,), daemon=True)
        cancelling.start()
        cancelling.join(timeout=0.5)
        waited.append((cancelling.is_alive(), command_runs.get(run_id)["cancel_requested"]))

    command_start.while_locked = cancel_meanwhile
    row = held.enqueue("ai")
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert waited == [(True, False)]
    assert (done["status"], done["error_code"]) == ("cancelled", command_queue.CANCELLED)
    assert done["target_pid"] and not held.gate.exists()


# -- force end ------------------------------------------------------------------------------------

def test_forced_end_of_a_waiting_request_cancels_it(store, tmp_path):
    row = command_queue.enqueue("card", ["x"], tmp_path)
    ended = command_queue.force_end("card", row["run_id"])
    assert (ended["status"], ended["error_code"], ended["cancel_requested"]) == (
        "cancelled", command_queue.FORCE_ENDED, True)
    assert command_queue.dispatch_once() == 0


@pytest.mark.parametrize("kind, lease_offset, stamped", [
    ("this", 600, False),
    ("dead", -120, False),
    ("live", 600, False),
    ("foreign", -120, False),
    ("unknown", -120, True),
])
def test_forced_end_of_a_running_request_ends_it_whoever_holds_it(store, tmp_path, kind, lease_offset, stamped):
    claim = seed.owner(kind)
    row = seed.claimed_run("ai", claim, tmp_path, lease_offset=lease_offset, ram_mb=3072)
    if stamped:
        assert command_runs.mark_spawn_started(row["run_id"], claim, "posix_supervisor", "{}")
    ended = command_queue.force_end("ai", row["run_id"])
    assert (ended["status"], ended["error_code"], ended["cancel_requested"]) == (
        "cancelled", command_queue.FORCE_ENDED, True)
    assert ended["lease_owner"] == command_runs.FORCE_ENDED_PREFIX + claim
    assert (ended["lease_until"], ended["ram_mb"], ended["recovery_reason"]) == (None, 0, "force_ended_by_user")
    assert ended["finished_at"] and command_queue.usage()["running"]["ai"] == 0
    assert command_runs.finish(row["run_id"], claim, command_runs.COMPLETED) is None
    assert command_runs.renew(row["run_id"], claim, command_runs.stamp(60)) is None


def test_forced_end_of_a_finished_request_changes_nothing(store, tmp_path):
    row = seed.claimed_run("ai", "worker#1", tmp_path, lease_offset=600)
    done = command_runs.finish(row["run_id"], "worker#1", command_runs.COMPLETED, exit_code=0)
    assert command_queue.force_end("ai", row["run_id"]) == done


def test_forced_end_of_an_unknown_request_returns_nothing(store):
    assert command_queue.force_end("ai", "cr_missing") is None


# -- cancel_source (a card run nobody waits for any more) ------------------------------------------

def test_cancel_source_cancels_the_waiting_requests_of_that_source_only(store, tmp_path):
    mine = [command_queue.enqueue("card", ["x"], tmp_path, source_ref="card:run_a") for _ in range(2)]
    other = command_queue.enqueue("card", ["x"], tmp_path, source_ref="card:run_b")
    rows = command_queue.cancel_source("card:run_a")
    assert sorted(r["run_id"] for r in rows) == sorted(r["run_id"] for r in mine)
    assert all((r["status"], r["error_code"]) == ("cancelled", command_queue.CANCELLED) for r in rows)
    assert row_of(other)["status"] == "queued"
    assert command_queue.cancel_source("card:run_a") == [] and command_queue.cancel_source("card:none") == []


@pytest.mark.parametrize("kind, status, error_code", [
    pytest.param("dead", "cancelled", command_queue.CANCELLED, marks=LINUX),
    ("live", "running", None),
    ("this", "running", None),
])
def test_cancel_source_ends_a_running_request_at_once_only_when_its_server_is_dead(store, tmp_path, kind, status,
                                                                                  error_code):
    claim = seed.owner(kind)
    row = seed.claimed_run("card", claim, tmp_path, lease_offset=600, source_ref="card:run_a")
    (current,) = command_queue.cancel_source("card:run_a")
    assert current["run_id"] == row["run_id"]
    assert (current["status"], current["error_code"], current["cancel_requested"]) == (status, error_code, True)
    if status == "running":
        assert current["lease_owner"] == claim
    else:
        assert current["requeue_count"] == 0
