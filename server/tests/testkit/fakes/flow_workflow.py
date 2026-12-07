"""Fakes of the flow/workflow tests: races, AI runs that hold a Flow, and the row lock of a work base change.

A race fixture returns ``arm``; ``arm(competitor)`` makes the next such write run ``competitor()`` first, once. The competitor
writes through the seed helpers, so its change is committed before the write under test starts.

``ai_runs`` registers run records in the invoke engine's live-run table, as an admission leaves them.
``work_base_row_lock`` makes the first work base change that takes the row lock wait inside it until a second change asks
for the same lock, so the second change really contends (``race_after_work_base_read`` finishes a competitor before the
lock is asked for).
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

HOLD_LIMIT_SECONDS = 10

@pytest.fixture
def race_before_cas(monkeypatch):
    """``arm(competitor)``: ``competitor()`` runs right before the next compare-and-swap UPDATE of the store."""
    from flowgate.infra.db import connection

    waiting = []
    original = connection.FlowGateStore.update_cas

    def update_cas(self, *args, **kwargs):
        while waiting:
            waiting.pop(0)()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(connection.FlowGateStore, "update_cas", update_cas)
    return waiting.append


@pytest.fixture
def race_after_work_base_read(monkeypatch):
    """``arm(competitor)``: ``competitor()`` runs once a work base change has read and validated the branch, before it
    takes the row lock."""
    from flowgate.infra.git.base import group_work

    waiting = []
    original = group_work.validate_group_work_base_ref

    def validated(*args, **kwargs):
        ref = original(*args, **kwargs)
        while waiting:
            waiting.pop(0)()
        return ref

    monkeypatch.setattr(group_work, "validate_group_work_base_ref", validated)
    return waiting.append


@pytest.fixture
def ai_runs():
    """``ai_runs.add(flow, run_id)`` makes ``run_id`` a live run of the Flow; ``ai_runs.finish(run_id)`` ends it.

    The records leave the live-run table when the test ends.
    """
    from flowgate.ai.invoke.engine import runtime

    seam = runtime._svc()
    added: list[str] = []

    def add(flow: dict, run_id: str) -> None:
        with seam._runs_lock:
            seam._runs[run_id] = {"run_id": run_id, "group_id": flow["group_id"], "project_id": flow["project_id"],
                                  "status": "running", "doc_ref": None, "mode": "single"}
        added.append(run_id)

    def finish(run_id: str) -> None:
        with seam._runs_lock:
            seam._runs[run_id]["status"] = "finished"

    try:
        yield SimpleNamespace(add=add, finish=finish)
    finally:
        with seam._runs_lock:
            for run_id in added:
                seam._runs.pop(run_id, None)


class RowLockContention:
    """What happened around the row lock of a work base change.

    ``first_inside`` is set once the first change holds the lock and is about to save; it waits there until the second
    change has asked for the lock (``second_waiting``). ``order`` lists the steps as they happened and ``second_saw`` is
    the stored work base the second change read once it got the lock.
    """

    def __init__(self):
        self.first_inside = threading.Event()
        self.second_waiting = threading.Event()
        self.order: list[str] = []
        self.second_saw = None
        self.first_thread = None
        self._guard = threading.Lock()


@pytest.fixture
def work_base_row_lock(monkeypatch):
    """A ``RowLockContention`` watching ``lock_group_row`` and the conditional save of a work base change."""
    from flowgate.infra.git.base import group_work

    contention = RowLockContention()
    lock_row, save = group_work.lock_group_row, group_work._save_work_base_ref

    def locked(group_id):
        me = threading.get_ident()
        with contention._guard:
            if contention.first_thread is None:
                contention.first_thread = me
            second = contention.first_thread != me
            contention.order.append("second-asks" if second else "first-asks")
        if second:
            contention.second_waiting.set()
        row = lock_row(group_id)
        contention.order.append("second-locked" if second else "first-locked")
        if second:
            contention.second_saw = (row or {}).get("work_base_ref")
        return row

    def saved(group_id, stored, ref):
        if threading.get_ident() == contention.first_thread:
            contention.first_inside.set()
            contention.second_waiting.wait(HOLD_LIMIT_SECONDS)
        return save(group_id, stored, ref)

    monkeypatch.setattr(group_work, "lock_group_row", locked)
    monkeypatch.setattr(group_work, "_save_work_base_ref", saved)
    return contention
