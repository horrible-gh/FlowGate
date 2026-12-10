"""Keep process-local AI state within the lifetime of its test database."""
from __future__ import annotations

import sys
import threading
import time

import pytest


def _background_threads():
    """Workers that can still use the store after their public run status is finished."""
    for thread in threading.enumerate():
        if thread.name.startswith("ai-invoke-aiv2_"):
            yield thread
        elif isinstance(thread, threading.Timer) and getattr(thread.function, "__module__", "") == (
                "flowgate.flow.graph.run.execution.service"):
            thread.cancel()
            yield thread


def drain() -> None:
    """Leave the current store and fakes installed until run finalization has returned."""
    deadline = time.monotonic() + 30
    while workers := list(_background_threads()):
        for worker in workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        if time.monotonic() >= deadline:
            remaining = list(_background_threads())
            if remaining:
                pytest.fail(f"AI background work did not stop: {[w.name for w in remaining]}")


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
