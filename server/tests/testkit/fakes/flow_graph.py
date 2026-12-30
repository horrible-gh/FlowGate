"""Graph AI node start: a starter that records the start jobs a run hands out instead of starting AI.

The run's document executor hands an AI card's work to one starter (``engine.nodes.dispatch``'s
``set_ai_starter`` seam, called after the commit). The fake records each job, so a run's openings can be
checked without the AI invoke stack; ``fail_next`` makes the next start raise (the node records
``ai_invoke_failed``).
"""
from __future__ import annotations

import pytest


class RecordingStarter:
    def __init__(self):
        self.jobs: list[dict] = []
        self._failures: list[Exception] = []
        self.wired = None                       # the starter this fake replaced (``ai_starts``)
        self._forward = None

    def start_for_real(self) -> None:
        """From now on a recorded job is also handed on to the starter this fake replaced."""
        self._forward = self.wired

    def fail_next(self, error: Exception | None = None) -> "RecordingStarter":
        self._failures.append(error or RuntimeError("provider unavailable"))
        return self

    def __call__(self, job: dict):
        self.jobs.append(job)
        if self._failures:
            raise self._failures.pop(0)
        if self._forward is not None:
            return self._forward(job)
        return {"ok": True, "run_id": f"aiv_fake_{len(self.jobs)}"}

    @property
    def node_keys(self) -> list[str]:
        return [job["node_key"] for job in self.jobs]


@pytest.fixture
def ai_starts():
    """A ``RecordingStarter`` wired as the Graph AI node starter for this test."""
    from flowgate.flow.graph.engine.nodes import dispatch

    fake = RecordingStarter()
    fake.wired = previous = dispatch.set_ai_starter(fake)
    try:
        yield fake
    finally:
        dispatch.set_ai_starter(previous)


class RecordingStopHandler:
    def __init__(self):
        self.calls: list[tuple] = []
        self.error: Exception | None = None

    def __call__(self, flow_id: str, run_id: str, reason: str) -> None:
        self.calls.append((flow_id, run_id, reason))
        if self.error is not None:
            raise self.error


@pytest.fixture
def run_stop_handler():
    """A recording handler on the run-stop port (``ports.run_stop_hooks``) for this test; set ``.error`` to make it raise."""
    from flowgate.flow.graph.ports import run_stop_hooks

    handler = RecordingStopHandler()
    previous = run_stop_hooks._handler
    run_stop_hooks.register(handler)
    try:
        yield handler
    finally:
        run_stop_hooks.register(previous)


@pytest.fixture
def run_clock_stands_still(monkeypatch):
    """Every write of the run store has the same time stamp, as writes within one millisecond do."""
    from flowgate.flow.graph.store import run_store

    monkeypatch.setattr(run_store, "utc_now_ms", lambda: "2026-01-05T00:00:00.000+00:00")


@pytest.fixture
def unwired_execution_hooks():
    """The Graph execution port (``ports.graph_execution_hooks``) with no handler, as before the start sequence."""
    from flowgate.flow.graph.ports import graph_execution_hooks

    previous = graph_execution_hooks._handler
    graph_execution_hooks.unregister()
    try:
        yield graph_execution_hooks
    finally:
        graph_execution_hooks.register(previous)


@pytest.fixture
def undecided_policy():
    """``undecided_policy(key)`` makes the system default of the Graph policy ``key`` undecided for this test, as it
    was before its rule was decided (``model.policies.set_system_default``); the decided default comes back after."""
    from flowgate.flow.graph.model import policies

    previous: dict[str, tuple[str, str]] = {}

    def make(key: str) -> None:
        old = policies.set_system_default(key, policies.UNDECIDED, policies.UNDECIDED_IMPL_VERSION)
        previous.setdefault(key, old)

    yield make
    for key, (value, version) in previous.items():
        policies.set_system_default(key, value, version)


@pytest.fixture
def short_flow_guard_wait(monkeypatch):
    """The Flow guard's in-process lock is given up after 50 ms instead of ``flow_guard.FLOW_LOCK_WAIT_SEC``."""
    from flowgate.flow.graph.canvas import flow_guard

    monkeypatch.setattr(flow_guard, "FLOW_LOCK_WAIT_SEC", 0.05)


@pytest.fixture
def before_conversion_guard(monkeypatch):
    """``before_conversion_guard(step)``: ``step()`` runs once when the next R <-> B conversion has passed the checks of
    its route and is about to take its guard, as another request that commits right there does."""
    from flowgate.flow.card.document_edit.bridges import generated

    steps, convert = [], generated.flow_guard.run_in_document_guard

    def guarded(*args, **kwargs):
        if steps:
            steps.pop()()
        return convert(*args, **kwargs)

    monkeypatch.setattr(generated.flow_guard, "run_in_document_guard", guarded)
    return steps.append


@pytest.fixture
def fail_root_binding_move(monkeypatch):
    """``fail_root_binding_move()``: the next move of a Flow's root binding to a converted root is written and then
    fails."""
    from flowgate.flow.graph.store import assignment_store

    move, failures = assignment_store.move_root_binding, []

    def moved(*args):
        count = move(*args)
        if failures:
            raise failures.pop()
        return count

    monkeypatch.setattr(assignment_store, "move_root_binding", moved)
    return lambda: failures.append(RuntimeError("binding store down"))


@pytest.fixture
def unreadable_start_document(monkeypatch):
    from flowgate.flow.graph.engine.nodes import ai_node_starter

    def broken(_doc_id):
        raise RuntimeError("store down")

    monkeypatch.setattr(ai_node_starter.db_documents, "get_by_id", broken)


@pytest.fixture
def keep_saved_draft(monkeypatch):
    """Keep the saved draft rather than automatically adopting it for an idle run."""
    from flowgate.flow.graph.engine import graph_service

    monkeypatch.setattr(graph_service, "_adopt_when_idle", lambda *args, **kwargs: None)


@pytest.fixture
def queued_draft_adoptions(monkeypatch):
    """Collect post-save adoption callbacks so tests can run them in a chosen order."""
    from flowgate.flow.graph.engine import graph_service

    queued = []
    monkeypatch.setattr(graph_service, "after_release", queued.append)
    return queued


@pytest.fixture
def draft_adoption_releases(monkeypatch):
    """Set the card keys whose pending release would prevent idle draft adoption."""
    from flowgate.flow.graph.run import revision

    def set_keys(keys):
        monkeypatch.setattr(revision, "draft_adoption_releases", lambda group: frozenset(keys))

    return set_keys
