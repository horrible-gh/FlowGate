"""a Graph node's card restarts reach the AI invoke engine.

A Graph node starts its AI as one single 'new' run (``ai_node_starter``), and a single run was always
one-shot: the no-output retry (0359 / 0443) was continuous-only. The card's restart setting rides the start
as ``node_restart_max_attempts``; only that run opens the retry, on the same AI, with the 0443 meaning
(N restarts = N + 1 attempts, -1 until it works, 0 one-shot). Every other single run stays one-shot.

The engine is the real one with the 0359 no-database harness (its ``env`` fixture and scripted CLI worker);
the branch merge claim and the approval freeze claim, which read the database, answer "no claim" here.
"""
from __future__ import annotations

import os
import sys

import pytest
import threading
import time
from pathlib import Path

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")

_SERVER_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_SERVER_DIR))

from flowgate.ai.invoke import service as svc  # noqa: E402
from tests.modules.flow_gate.test_ai_invoke_no_output_retry_0359 import (  # noqa: E402,F401 — the same harness, fixture included
    DOC_REF,
    GROUP,
    _scripted_worker,
    _wait_finished,
    env,
)


@pytest.fixture
def run_identity_db(migrated_sqlite_db, monkeypatch):
    """the 0359 harness has no database, but ``start_run`` allocates its run id from the run-id
    allocator contract and claims it (``ai_run_identity``), both of which read the database. Run on its own (or in
    another order, as ``--dist loadfile`` does) it used to fail with ``'NoneType' ... 'execute'`` and only passed when
    an earlier module had left a store behind. Give it its own migrated SQLite store with the contract initialized, the
    real allocator and claim path unchanged (the same setup ``integration/ai_run_identity`` uses)."""
    from datetime import datetime, timezone

    import sqlite3

    from flowgate.ai.invoke.repository import ai_run_identity
    from flowgate.infra.db import connection
    from tests.integration.ai_run_identity.test_ai_run_identity_0138 import open_store

    path = migrated_sqlite_db("restart-run-identity.db")
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
    store = open_store(path)
    now = datetime.now(timezone.utc).isoformat()
    store._execute("INSERT INTO projects (project_id, project_name, created_at, updated_at) VALUES (?, ?, ?, ?)",
                   ["flowgate", "FlowGate", now, now])
    store._execute("INSERT INTO groups (group_id, project_id, module, title, created_at, updated_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)", [GROUP, "flowgate", "default", "Restart", now, now])
    monkeypatch.setattr(connection, "STORE", store)
    ai_run_identity.initialize(scratch_roots=[])
    yield store
    store._db.close()


@pytest.fixture
def engine(env, run_identity_db, monkeypatch):
    from flowgate.flow.card.document_edit.rules import write_gate
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.flow.graph.ports import card_document_ports
    from flowgate.delivery.gate.merge import review as git_service

    # The run scratch's journal lock goes through the document write gate, which the server startup registers; wire
    # the real one here (as 0121 / 0143 do) instead of relying on an earlier module to have left it registered.
    monkeypatch.setitem(card_document_ports._handlers, card_document_ports.DOCUMENT_WRITE_GATE, write_gate.dispatch)
    # The admission's final fence asks the providers table whether each chain provider is runnable; the 0359 harness
    # keeps its providers in memory (``env["chain"]``), so answer from there with the same enabled rule.
    from flowgate.ai.providers.repository import ai_providers

    monkeypatch.setattr(ai_providers, "get_runnable_row", lambda pid, issued_to=None: next(
        (p for p in env["chain"]["providers"] if p["id"] == pid), None))
    monkeypatch.setattr(git_service, "get_branch_merge_group_claim", lambda group_id: None)
    monkeypatch.setattr(db_jobs, "get_group_freeze_claim", lambda group_id: None)
    # This suite exercises the real identity claim; override the no-DB harness
    # allocator stub with the committed allocator backed by run_identity_db.
    from flowgate.ai.invoke.repository import ai_run_identity
    monkeypatch.setattr(svc, "_next_run_id", ai_run_identity.allocate)
    return env


def _start_node_run(**kw):
    """A Graph node's AI start exactly as ``ai_node_starter.start_ai_invoke`` makes it (single, new)."""
    return svc.start_run(
        project_id="flowgate",
        module="default",
        group_id=GROUP,
        doc_ref=DOC_REF,
        action_scope="new",
        mode="single",
        continuation_target_seq=None,
        continuation_review_mode=False,
        continuation_instruction_mode=None,
        continuation_locale=None,
        issued_to="usr_admin",
        api_base_url="http://127.0.0.1:1/flowgate/api/v1",
        mention_builder=lambda raw, scratch: "## prompt\n",
        **kw,
    )


def test_a_node_run_retries_no_output_on_the_same_ai_by_its_card_restarts(engine, monkeypatch):
    launches = _scripted_worker(engine, monkeypatch, [("could not work", False)] * 4)
    run = _wait_finished(_start_node_run(node_restart_max_attempts=2)["run_id"])
    assert launches == ["aip_1"] * 3                                      # 1 attempt + 2 restarts, same AI
    assert (run["attempts_used"], run["attempts_max"], run["outcome"]) == (3, 3, "none")


def test_a_node_run_stops_restarting_once_its_document_lands(engine, monkeypatch):
    launches = _scripted_worker(engine, monkeypatch, [("could not work", False), ("done", True)])
    run = _wait_finished(_start_node_run(node_restart_max_attempts=2)["run_id"])
    assert launches == ["aip_1"] * 2
    assert (run["attempts_used"], run["outcome"]) == (2, "complete")


def test_zero_restarts_keep_a_node_run_one_shot(engine, monkeypatch):
    launches = _scripted_worker(engine, monkeypatch, [("could not work", False)] * 2)
    run = _wait_finished(_start_node_run(node_restart_max_attempts=0)["run_id"])
    assert launches == ["aip_1"]
    assert (run["attempts_used"], run["attempts_max"]) == (1, 1)


def test_every_other_single_run_stays_one_shot(engine, monkeypatch):
    launches = _scripted_worker(engine, monkeypatch, [("could not work", False)] * 2)
    run = _wait_finished(_start_node_run()["run_id"])                     # no card pick: as before
    assert launches == ["aip_1"]
    assert (run["attempts_used"], run["attempts_max"]) == (1, 1)


def test_only_a_run_the_pick_opened_is_eligible():
    run = {"mode": "single", "action_scope": "new", "cancel_event": threading.Event(), "end_reason": "exited",
           "pause_requested": False, "completion_oracle": None, "docs_target": 1, "docs_reached": 0,
           "attempts_used": 1, "attempts_max": 3, "group_id": GROUP, "started_mono": time.monotonic(),
           "timeout_sec": 3600, "outcome": "none"}
    assert svc._retry_eligible(run) is False
    assert svc._retry_eligible({**run, "node_restart_open": True}) is True
    assert svc._retry_eligible({**run, "node_restart_open": True, "attempts_used": 3}) is False
