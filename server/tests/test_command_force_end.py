"""명령 실행 screen [강제종료]: one row of the waiting / running list ends now, whatever holds it.

- A waiting command is cancelled; a running one whose owner is not proved dead (the case the
  recovery keeps forever) is ended too, giving its line's room and its RAM back, and the worker
  that held it can write nothing more.
- A Self-check run left ``pending`` / ``running`` is written cancelled without the owner-server
  proof, audited, its locks released and the Self-check queue woken.
- The route answers ``{"ended": true}``; an unknown request or line is 404.
"""
from __future__ import annotations

import json
import threading

import pytest

from flowgate.infra.db import connection
from flowgate.infra.process import command_limits, command_queue, command_runs, memory_limit

pytestmark = [pytest.mark.area("card.settings")]

OTHER = "other-instance#abc"


@pytest.fixture
def store(migrated_sqlite_db, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper

    path = migrated_sqlite_db("command_force_end.db")
    local, opened = threading.local(), []

    def thread_store():
        current = getattr(local, "store", None)
        if current is None:
            current = object.__new__(connection.FlowGateStore)
            current._db, current._sq = SQLiteWrapper(path), None
            local.store = current
            opened.append(current)
        return current

    monkeypatch.setattr(connection, "get_store", thread_store)
    monkeypatch.setattr(command_runs, "get_store", thread_store)
    monkeypatch.setattr(memory_limit, "status", lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None})
    monkeypatch.setattr(command_limits, "budget_mb", lambda: (4096, "saved"))
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, 1024, 1))
    monkeypatch.setattr(command_limits, "peak_7d", lambda line: None)
    try:
        yield thread_store()
    finally:
        for current in opened:
            try:
                current._db.close()
            except Exception:
                pass


@pytest.fixture
def started(monkeypatch):
    runs: list[tuple[dict, object]] = []
    monkeypatch.setattr(command_queue, "_start_run", lambda row, slot: runs.append((row, slot)))
    return runs


def test_a_waiting_command_is_cancelled(store, started, tmp_path):
    first = command_queue.enqueue("ai", ["a1"], tmp_path)
    waiting = command_queue.enqueue("ai", ["a2"], tmp_path)
    assert command_queue.dispatch_once() == 1
    ended = command_queue.force_end("ai", waiting["run_id"])
    assert ended["status"] == "cancelled" and ended["error_code"] == command_queue.FORCE_ENDED
    assert command_runs.get(first["run_id"])["status"] == "running"     # the other row is untouched


def test_a_running_command_held_by_an_unproven_owner_ends_and_frees_its_room(store, started, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import proof

    stuck = command_queue.enqueue("ai", ["stuck"], tmp_path)
    after = command_queue.enqueue("ai", ["after"], tmp_path)
    assert command_queue.dispatch_once() == 1
    (row, slot), = started
    slot.release()
    store._execute("UPDATE command_runs SET lease_owner = ?, lease_until = ? WHERE run_id = ?",
                   [OTHER, command_runs.stamp(-3600), stuck["run_id"]])
    monkeypatch.setattr(proof, "owner_server_state", lambda instance: proof.Proof(proof.UNKNOWN))
    assert command_queue.maintain()["held"] == 1                        # recovery alone keeps it
    host = command_queue._host()
    assert command_runs.reserved_mb(host) == 1024

    ended = command_queue.force_end("ai", stuck["run_id"], "operator")
    assert ended["status"] == "cancelled" and ended["error_code"] == command_queue.FORCE_ENDED
    assert ended["lease_owner"].startswith(command_runs.FORCE_ENDED_PREFIX)
    assert command_runs.running_count(host, "ai") == 0 and command_runs.reserved_mb(host) == 0
    assert command_runs.finish(stuck["run_id"], OTHER, "completed") is None   # the old worker writes nothing
    assert command_runs.renew(stuck["run_id"], OTHER, command_runs.stamp(60)) is None
    assert command_queue.dispatch_once() == 1                           # the next one takes the room
    assert started[-1][0]["run_id"] == after["run_id"]


def test_an_ended_or_unknown_command(store, started, tmp_path):
    row = command_queue.enqueue("card", ["c"], tmp_path)
    command_queue.cancel(row["run_id"])
    assert command_queue.force_end("card", row["run_id"])["error_code"] == command_queue.CANCELLED
    assert command_queue.force_end("card", "cr_missing") is None


# ── Self-check ───────────────────────────────────────────────────────────────

@pytest.fixture
def audit_store(monkeypatch):
    import sqlite3
    from contextlib import contextmanager
    from flowgate.delivery.report.repository import tr_self_check_runs as runs
    from flowgate.flow.workflow.repository import workflow_events
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE tr_self_check_runs (self_check_run_id TEXT PRIMARY KEY, project_id TEXT,
          group_id TEXT, status TEXT, recovery_state TEXT, recovery_reason TEXT, error_code TEXT,
          active_key TEXT, cancel_requested INTEGER, updated_at TEXT, finished_at TEXT,
          host_node_key TEXT, enqueued_at TEXT);
        CREATE TABLE workflow_events (id INTEGER PRIMARY KEY, event_type TEXT, project_id TEXT,
          group_id TEXT, document_id TEXT, actor_user_id TEXT, from_state TEXT, to_state TEXT,
          metadata TEXT, created_at TEXT);
        INSERT INTO tr_self_check_runs VALUES
          ('scr_ghost', 'p', 'g', 'pending', 'none', NULL, NULL, 'p:g', 0, 'old', NULL, NULL, '2026-11-28T10:00:00');
    """)

    class Store:
        @contextmanager
        def transaction(self):
            with db:
                yield

        def _execute_affected(self, sql, args):
            return db.execute(sql, args).rowcount

        def _execute(self, sql, args):
            db.execute(sql, args)

        def _fetch_one(self, sql, args=None):
            value = db.execute(sql, args or []).fetchone()
            return dict(value) if value else None

    store = Store()
    monkeypatch.setattr(runs, "get_store", lambda: store)
    monkeypatch.setattr(workflow_events, "get_store", lambda: store)
    monkeypatch.setattr(runs, "get_run", lambda rid: store._fetch_one(
        "SELECT * FROM tr_self_check_runs WHERE self_check_run_id = ?", [rid]))
    monkeypatch.setattr(runs, "request_cancel", lambda rid: bool(store._execute_affected(
        "UPDATE tr_self_check_runs SET cancel_requested = 1 WHERE self_check_run_id = ?", [rid])))
    yield store
    db.close()


def test_force_end_by_user_needs_no_stop_request_and_is_audited(audit_store):
    from flowgate.delivery.report.repository import tr_self_check_runs as runs
    ended = runs.force_end_by_user("scr_ghost", "operator")
    assert ended["status"] == "cancelled" and ended["error_code"] == "selfcheck_force_ended"
    assert ended["active_key"] is None and ended["cancel_requested"] == 1
    event = audit_store._fetch_one("SELECT * FROM workflow_events")
    assert event["event_type"] == "selfcheck_force_end" and event["actor_user_id"] == "operator"
    assert json.loads(event["metadata"])["process_exit_confirmed"] is False
    assert runs.force_end_by_user("scr_ghost", "operator") is None
    assert audit_store._fetch_one("SELECT count(*) AS n FROM workflow_events")["n"] == 1


def test_a_left_self_check_run_is_ended_without_the_owner_proof(audit_store, store, monkeypatch):
    from flowgate.delivery.report.self_check import proof, service
    from flowgate.delivery.report.self_check import queue as selfcheck_queue

    calls = []
    monkeypatch.setattr(proof, "terminate_tree", lambda row, **kw: calls.append("kill") or proof.Proof(proof.UNKNOWN))
    monkeypatch.setattr(service.lock_manager, "selfcheck_release_recovered",
                        lambda project, group, rid: calls.append(("release", project, group, rid)))
    monkeypatch.setattr(selfcheck_queue, "cleanup_snapshot", lambda row: calls.append("snapshot"))
    monkeypatch.setattr(selfcheck_queue, "wake", lambda: calls.append("wake"))
    monkeypatch.setattr(service, "_emit", lambda row: calls.append(("emit", row["status"])))

    ended = command_queue.force_end("selfcheck", "scr_ghost", "operator")
    assert ended["status"] == "cancelled" and ended["error_code"] == "selfcheck_force_ended"
    assert calls == ["kill", ("release", "p", "g", "scr_ghost"), "snapshot", "wake", ("emit", "cancelled")]


def test_a_waiting_self_check_run_is_cancelled(audit_store, store, monkeypatch):
    from flowgate.delivery.report.self_check import queue as selfcheck_queue
    audit_store._execute("UPDATE tr_self_check_runs SET status = 'queued' WHERE self_check_run_id = ?", ["scr_ghost"])
    seen = []
    monkeypatch.setattr(selfcheck_queue, "cancel_waiting",
                        lambda rid, reason: seen.append((rid, reason)) or {"self_check_run_id": rid, "status": "cancelled"})
    assert command_queue.force_end("selfcheck", "scr_ghost")["status"] == "cancelled"
    assert seen == [("scr_ghost", selfcheck_queue.FORCE_ENDED)]


def test_route(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from flowgate.account.settings.system import routes

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    seen = []
    monkeypatch.setattr(command_queue, "force_end",
                        lambda line, rid, actor: seen.append((line, rid, actor)) or ({"run_id": rid} if rid != "nope" else None))
    route = next(r for r in app.routes if getattr(r, "path", "").endswith("/force-end"))
    for dependant in route.dependant.dependencies:
        app.dependency_overrides[dependant.call] = lambda: {"user_id": "operator"}
    client = TestClient(app)
    assert client.post("/api/v1/system/command-limits/queue/ai/cr_1/force-end").json() == {"ended": True}
    assert seen == [("ai", "cr_1", "operator")]
    assert client.post("/api/v1/system/command-limits/queue/ai/nope/force-end").status_code == 404
    assert client.post("/api/v1/system/command-limits/queue/bogus/cr_1/force-end").status_code == 404
