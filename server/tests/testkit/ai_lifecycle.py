"""Keep process-local AI state and background work within the lifetime of its test database."""
from __future__ import annotations

import sys
import threading
import time
import warnings
import weakref
from contextlib import suppress

import pytest

RUN_LIMIT_SECONDS = 30
WORK_LIMIT_SECONDS = 10

# Short background work of the server that uses the store until it ends by itself: the start of its thread's name and
# the file below ``flowgate`` that starts it. Loops that never end are not here; the fixture that starts one stops it.
WORK_THREADS = {
    "ai-run-scratch-sweep": "ai/invoke/engine/run_scratch.py",
    "token-scratch-sweep": "account/identity/tokens/scratch.py",
    "chat-command-": "interaction/chat/runtime/command.py",
    "command-card-": "card_commands/service.py",
    "command-run-": "infra/process/command_queue.py",
    "test-run-worktree": "ai/invoke/spec_execution.py",
    "check-target-": "delivery/gate/merge/finalize/target_view.py",
}
# ``ensure_worktree_async`` names no thread, so Python names it after the function it runs.
_WORKTREE_THREAD = "(ensure_worktree)"
_given_up: "weakref.WeakSet[threading.Thread]" = weakref.WeakSet()


def _run_threads():
    """Workers that can still use the store after their public run status is finished."""
    for thread in threading.enumerate():
        if thread.name.startswith("ai-invoke-aiv2_"):
            yield thread
        elif isinstance(thread, threading.Timer) and getattr(thread.function, "__module__", "") == (
                "flowgate.flow.graph.run.execution.service"):
            thread.cancel()
            yield thread


def _work_threads():
    for thread in threading.enumerate():
        named = thread.name.startswith(tuple(WORK_THREADS)) or thread.name.endswith(_WORKTREE_THREAD)
        if named and thread not in _given_up:
            yield thread


def _join(threads, deadline: float) -> None:
    for thread in threads:
        with suppress(RuntimeError):   # listed by another thread's start() a moment before it runs: asked again
            thread.join(max(0.0, deadline - time.monotonic()))


def drain(work_limit: float = WORK_LIMIT_SECONDS) -> None:
    """Leave the current store and fakes installed until the background work of the test has returned.

    An AI run that does not end fails the test. Other work is waited for ``work_limit`` seconds, counted from the end
    of the runs (they cancel their commands); what is left then is named in a warning and not waited for again.
    """
    runs_end, work_end = time.monotonic() + RUN_LIMIT_SECONDS, None
    while True:
        if runs := list(_run_threads()):
            _join(runs, runs_end)
            if time.monotonic() >= runs_end and (remaining := list(_run_threads())):
                pytest.fail(f"AI background work did not stop: {[w.name for w in remaining]}")
            continue
        work = list(_work_threads())
        if not work:
            return
        if work_end is None:
            work_end = time.monotonic() + work_limit
        if time.monotonic() >= work_end:
            _given_up.update(work)
            warnings.warn(f"background work outlived its test: {[w.name for w in work]}", RuntimeWarning, stacklevel=2)
            return
        _join(work, work_end)


def reset() -> None:
    """A new database restarts the run counter, just as a new server starts with empty registries."""
    gate = sys.modules.get("flowgate.flow.card.document_edit.chat.gate")
    if gate is not None:
        gate.reset()
    runtime = sys.modules.get("flowgate.ai.invoke.engine.runtime")
    if runtime is not None:
        seam = runtime._svc()
        with runtime._runs_lock:
            seam._runs.clear()
        with runtime._auto_resume_lock:
            seam._auto_resume.clear()
    for name in ("flowgate.interaction.chat.session.commands", "flowgate.interaction.chat.runtime.command"):
        commands = sys.modules.get(name)
        if commands is not None:
            with commands._lock:
                commands._closed_runs.clear()
                commands._launch_gates.clear()
    graph = sys.modules.get("flowgate.flow.graph.run.execution.service")
    if graph is not None:
        with graph._busy_retries_lock:
            graph._busy_retries.clear()
            graph._busy_pending.clear()
            graph._lease_retries.clear()
            graph._lease_pending.clear()
