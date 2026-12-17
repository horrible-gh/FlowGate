"""Deterministic admission and run records for manual and automatic conflict resolution."""
from __future__ import annotations

import threading
from contextlib import contextmanager

import pytest

PROVIDER = {"id": "prov-a", "name": "A"}


@pytest.fixture
def resolver_request(monkeypatch):
    """Keep the original request parameters available for inspection without building a prompt."""
    monkeypatch.setattr("flowgate.flow.graph.engine.nodes.ai_node_starter.api_base_url",
                        lambda user_id=None: "http://127.0.0.1:8000/flowgate/api/v1")
    monkeypatch.setattr("flowgate.delivery.gate.git_routes._resolve_conflict_mention_builder", lambda **kwargs: kwargs)


class ResolverAdmission:
    """Bind each accepted run as the engine does, leaving the test in charge of its completion."""

    def __init__(self):
        self.started = []
        self.refusal = None

    def start(self, **kwargs):
        from flowgate.ai.invoke.engine.runtime import _runs_lock
        from flowgate.delivery.gate.merge import resolver_continue

        if self.refusal is not None:
            raise self.refusal
        run = {"run_id": f"run-next-{len(self.started) + 1}", "merge_id": kwargs["merge_id"],
               "action_scope": "resolve_conflict"}
        self.started.append({**kwargs, "run_id": run["run_id"]})
        with _runs_lock:
            resolver_continue.bind_run(run)
        return {"run_id": run["run_id"]}


@pytest.fixture
def resolver_admission(monkeypatch, resolver_request):
    from flowgate.ai.invoke import service
    from flowgate.delivery.gate.merge import resolver_continue

    admission = ResolverAdmission()
    monkeypatch.setattr(resolver_continue, "ensure_loop", lambda: None)
    monkeypatch.setattr(service, "start_run", admission.start)
    return admission


@pytest.fixture
def next_runs(resolver_admission):
    return resolver_admission.started


@contextmanager
def live_resolver(group_id, merge_id, run_id):
    """Expose a live run for a cancellation, then remove it even if an assertion fails."""
    from flowgate.ai.invoke.engine import runtime

    svc = runtime._svc()
    record = {"run_id": run_id, "action_scope": "resolve_conflict", "merge_id": merge_id, "group_id": group_id,
              "mode": "single", "status": "running", "cancel_event": threading.Event()}
    with svc._runs_lock:
        assert run_id not in svc._runs
        svc._runs[run_id] = record
    try:
        yield record
    finally:
        with svc._runs_lock:
            svc._runs.pop(run_id, None)


@pytest.fixture
def lock_checks(monkeypatch, resolver_admission):
    """Try the continuation lock from another thread at both calls into the AI service."""
    from flowgate.ai.invoke import service
    from flowgate.delivery.gate.merge import resolver_continue

    checks = []

    def checked(name, call):
        def wrapper(*args, **kwargs):
            def probe():
                taken = resolver_continue.LOCK.acquire(timeout=2)
                if taken:
                    resolver_continue.LOCK.release()
                checks.append((name, taken))

            other = threading.Thread(target=probe)
            other.start()
            other.join()
            return call(*args, **kwargs)
        return wrapper

    for name in ("get_run_record", "start_run"):
        monkeypatch.setattr(service, name, checked(name, getattr(service, name)))
    return checks


@pytest.fixture
def merge_card(monkeypatch, resolver_request):
    """Drive the real step function with an in-memory coordinator, session and AI service."""
    from flowgate.flow.card.merge import auto_resolve as ar

    data = dict(state="running", attempt=1, max_attempts=3, attempts=[], unresolved=[], phase="next", ai_run_id=None)
    world = {"left": [f"p{i}.txt" for i in range(5)], "records": {}, "started": [], "cancelled": [],
             "row": {"merge_id": 7, "group_id": "g1", "node_key": "n1", "attempt_id": "a1", "run_id": "flow-run",
                     "state": "running", "version": 1, "owner": None, "claim_until": 0, "data": data}}

    def save(row):
        row["version"] += 1
        row["state"] = row["data"]["state"]

    def start_run(**kwargs):
        run = {"run_id": f"ai-{len(world['started']) + 1}", "merge_id": kwargs["merge_id"]}
        world["started"].append({**kwargs, "run_id": run["run_id"]})
        ar.bind_run(run)  # admission records the run before the worker
        return run

    monkeypatch.setattr(ar, "get", lambda merge_id: world["row"])
    monkeypatch.setattr(ar, "save", save)
    monkeypatch.setattr(ar, "notify", lambda row: None)
    monkeypatch.setattr(ar, "cancel", lambda row: world["cancelled"].append(row["data"].get("ai_run_id")))
    monkeypatch.setattr(ar, "providers", lambda row: ({"project_id": "p1", "module": "m"}, "u1", dict(PROVIDER)))
    monkeypatch.setattr(ar.run_store, "run_by_id", lambda run_id: {"status": "running"})
    monkeypatch.setattr(ar.sessions, "get_session", lambda merge_id: {"merge_id": merge_id, "status": "open"})
    monkeypatch.setattr(ar.sessions, "session_context", lambda session: {})
    monkeypatch.setattr(ar.sessions, "remaining_conflicts", lambda merge_id: list(world["left"]))
    monkeypatch.setattr("flowgate.ai.invoke.repository.group_ai_leases.get_active", lambda group_id: None)
    monkeypatch.setattr("flowgate.ai.invoke.repository.ai_invoke_runs.get", lambda run_id: world["records"].get(run_id))
    monkeypatch.setattr("flowgate.ai.invoke.service.get_run_record", lambda run_id: world["records"].get(run_id))
    monkeypatch.setattr("flowgate.ai.invoke.service.start_run", start_run)
    return world
