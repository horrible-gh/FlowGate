"""Failures of a running request: its process cannot start, it goes over its RAM ceiling, or its tree cannot be proved gone.

State machine of a claimed request (``command_runs.status``), entered through ``enqueue`` / ``dispatch_once``:
running -> failed (``command_spawn_failed``): no process could be started;
running -> failed (``command_memory_exceeded``): the kernel ended it for its RAM ceiling;
running -> running (held, ``recovery_reason`` = ``tree_unproven``): the spawn failed and the host cannot prove the
tree empty; once its claim lapses ``maintain`` keeps holding it, then ends it failed (``command_interrupted``) when
the tree is proved empty -- it is never started again.
"""
import os
import sys

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.delivery.report.self_check import proof
from flowgate.infra.process import command_limits, command_queue, command_runs
from testkit import wait
from testkit.fakes.infra_process import (  # noqa: F401 -- fixtures
    command_settings, held_spawn_failure, lapsed_leases, oom_kill, provable_tree, unprovable_tree)
from testkit.seed import infra_process as seed

pytestmark = pytest.mark.skipif(not (sys.platform.startswith("linux") and os.path.isdir("/proc")),
                                reason="the process tree of a run is proved from /proc")


def broken_request(tmp_path, line="ai"):
    """A request whose program does not exist, so no command process can start."""
    return command_queue.enqueue(line, [str(tmp_path / "no-such-program")], tmp_path, timeout_seconds=30)


def row_of(row):
    return command_runs.get(row["run_id"])


def finished(row):
    return command_queue.wait(row["run_id"], timeout_sec=30)


# -- the process cannot start ----------------------------------------------------------------------

@pytest.mark.parametrize("line", ["ai", "card", "test"])
def test_request_whose_program_cannot_start_fails_with_the_spawn_error(store, provable_tree, tmp_path, line):
    row = broken_request(tmp_path, line)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["error_code"]) == ("failed", command_queue.SPAWN_FAILED)
    assert done["exit_code"] is None and done["finished_at"] and done["lease_until"] is None
    assert done["stderr_tail"] and done["requeue_count"] == 0


def test_line_room_is_given_back_after_a_spawn_failure(store, command_settings, held_spawn_failure, tmp_path):
    command_settings(ai_concurrency=1)
    broken = broken_request(tmp_path)
    next_one = command_queue.enqueue("ai", seed.python_argv("print('next')"), tmp_path, timeout_seconds=30)
    reached, release = held_spawn_failure
    try:
        assert command_queue.dispatch_once() == 1
        assert reached.wait(10)
        assert row_of(broken)["status"] == "running"
        assert row_of(next_one)["status"] == "queued"
    finally:
        release.set()
    failed = finished(broken)
    assert (failed["status"], failed["error_code"]) == ("failed", command_queue.SPAWN_FAILED)
    assert failed["lease_until"] is None
    assert command_queue.dispatch_once() == 1
    done = finished(next_one)
    assert done["status"] == "completed" and "next" in done["stdout_tail"]


# -- the command goes over its RAM ceiling -------------------------------------------------------------

def test_command_ended_for_its_ram_ceiling_fails_as_memory_exceeded(store, oom_kill, tmp_path):
    row = command_queue.enqueue("ai", seed.python_argv("print('big')"), tmp_path, timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["error_code"], done["memory_exceeded"]) == (
        "failed", command_queue.MEMORY_EXCEEDED, True)
    assert done["timed_out"] is False and done["finished_at"]
    ceiling = command_limits.limits("ai").ram_mb
    assert done["stderr_tail"].endswith(f"{command_limits.MEMORY_EXCEEDED_TEXT} (RAM {ceiling} MB)")


def test_command_within_its_ram_ceiling_is_not_marked_memory_exceeded(store, tmp_path):
    row = command_queue.enqueue("ai", seed.python_argv("print('small')"), tmp_path, timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = finished(row)
    assert (done["status"], done["error_code"], done["memory_exceeded"]) == ("completed", None, False)


# -- the process tree cannot be proved gone ----------------------------------------------------------------

def held_after_failed_spawn(tmp_path, command_settings):
    command_settings(ai_concurrency=1)
    row = broken_request(tmp_path)
    assert command_queue.dispatch_once() == 1
    wait.until(lambda: row_of(row)["recovery_reason"] == proof.TREE_UNPROVEN, timeout=30,
               message="the spawn failure was never left to recovery")
    return row


def test_failed_spawn_with_an_unprovable_tree_keeps_the_request_running(store, unprovable_tree, command_settings,
                                                                        tmp_path, caplog):
    row = held_after_failed_spawn(tmp_path, command_settings)
    kept = row_of(row)
    assert (kept["status"], kept["error_code"], kept["finished_at"]) == ("running", None, None)
    assert kept["lease_owner"] and kept["spawn_started_at"] and unprovable_tree.asked == 1
    wait.until(lambda: "processes not proved gone (unknown {})" in caplog.text, timeout=10,
               message="the warning did not say what was unproven")
    waiting = command_queue.enqueue("ai", seed.python_argv("print('wait')"), tmp_path)
    assert command_queue.dispatch_once() == 0 and row_of(waiting)["status"] == "queued"


def test_held_request_is_recovered_failed_once_its_tree_is_proved_empty(store, lapsed_leases, unprovable_tree,
                                                                        command_settings, tmp_path):
    row = held_after_failed_spawn(tmp_path, command_settings)
    wait.until(lambda: command_queue.maintain()["held"] == 1, timeout=30, message="recovery never held it")
    still = row_of(row)
    assert (still["status"], still["recovery_reason"]) == ("running", proof.TREE_UNPROVEN)
    unprovable_tree.lift()
    recovered = command_queue.maintain()
    assert recovered["ended"] == 1, (recovered, row_of(row))
    after = row_of(row)
    assert (after["status"], after["error_code"], after["requeue_count"]) == ("failed", command_queue.INTERRUPTED, 0)
    assert after["finished_at"] and command_queue.dispatch_once() == 0
