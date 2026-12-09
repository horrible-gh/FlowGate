"""The command queue for the tests that run queued commands: its real controller thread, or scripted ends.

A started server runs the controller; ``command_controller`` does the same for one test, so a queued command is
admitted, run and answered, and stops it afterwards.

``scripted_command_queue`` instead ends each command queued on the test line with a scripted row and runs nothing,
for the ends a real run cannot reach in a test: the 120-second limit, the queue's wait limit, a cancel while the
command waits. Commands on the other lines go to the real queue.

    scripted_command_queue.ends(status="failed", exit_code=None, timed_out=1, error_code="command_timed_out")
    scripted_command_queue.holds_until_cancelled()     # wait() returns once its ``cancelled()`` turns true
"""
from __future__ import annotations

import threading
import time

import pytest

SCRIPTED_RUN_PREFIX = "cr_scripted_"
HOLD_LIMIT_SECONDS = 15
HOLD_POLL_SECONDS = 0.02
# A test-line command that ran 2 seconds and passed one unittest test.
FINISHED = {"status": "completed", "exit_code": 0, "timed_out": 0, "memory_exceeded": 0, "stdout_tail": "",
            "stderr_tail": "Ran 1 test in 0.0s\n\nOK\n", "error_code": None,
            "started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:00:02"}


@pytest.fixture
def command_controller():
    """The controller thread of the command queue runs, as on a started server."""
    from flowgate.infra.process import command_queue

    command_queue.start()
    try:
        yield
    finally:
        command_queue.shutdown()


class ScriptedQueue:
    """Test-line commands end with the scripted row (``ends``) or wait for a cancel (``holds_until_cancelled``)."""

    def __init__(self, real_enqueue, real_wait):
        self._real_enqueue, self._real_wait = real_enqueue, real_wait
        self._row = dict(FINISHED)
        self._hold = False
        self._pause = threading.Event()        # never set: a bounded pause between two looks at ``cancelled()``
        self.calls: list[dict] = []            # every test-line command: line, argv, cwd and the keyword arguments
        self.waiting = threading.Event()       # set once a held command waits
        self.cancel_seen = threading.Event()   # set when the held command's ``cancelled()`` turned true

    def ends(self, **fields) -> "ScriptedQueue":
        """The next test-line commands end with ``FINISHED`` updated by ``fields``."""
        self._row, self._hold = {**FINISHED, **fields}, False
        return self

    def holds_until_cancelled(self) -> "ScriptedQueue":
        """The next test-line commands wait until the waiter's ``cancelled()`` is true, then end cancelled."""
        self._hold = True
        return self

    def enqueue(self, line, argv, cwd, **kwargs):
        from flowgate.infra.process import command_limits

        if line != command_limits.TEST:
            return self._real_enqueue(line, argv, cwd, **kwargs)
        run_id = f"{SCRIPTED_RUN_PREFIX}{len(self.calls) + 1}"
        self.calls.append({"line": line, "argv": list(argv), "cwd": str(cwd), **kwargs})
        return {"run_id": run_id, "status": "queued"}

    def wait(self, run_id, *, timeout_sec=None, cancelled=None):
        if not str(run_id).startswith(SCRIPTED_RUN_PREFIX):
            return self._real_wait(run_id, timeout_sec=timeout_sec, cancelled=cancelled)
        if not self._hold:
            return {"run_id": run_id, **self._row}
        self.waiting.set()
        deadline = time.monotonic() + HOLD_LIMIT_SECONDS
        while time.monotonic() < deadline:
            if cancelled is not None and cancelled():
                self.cancel_seen.set()
                break
            self._pause.wait(HOLD_POLL_SECONDS)
        return {"run_id": run_id, **FINISHED, "status": "cancelled", "exit_code": None, "stderr_tail": "",
                "error_code": "command_cancelled", "finished_at": None}


@pytest.fixture
def scripted_command_queue(monkeypatch):
    """Commands queued on the test line end as scripted (``ScriptedQueue``) instead of running."""
    from flowgate.infra.process import command_queue

    queue = ScriptedQueue(command_queue.enqueue, command_queue.wait)
    monkeypatch.setattr(command_queue, "enqueue", queue.enqueue)
    monkeypatch.setattr(command_queue, "wait", queue.wait)
    return queue
