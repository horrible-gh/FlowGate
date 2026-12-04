"""F127-8: a restart while card commands run and wait.

- The card's queue requests carry its run (``card:<command_run_id>``); the card recovery cancels them
  before the queue starts, a running one of a server proved dead is ended at once (not after its lease).
- A card command whose process ended with its owner is worded as interrupted, a spawn failure is not.
"""
from __future__ import annotations

import shlex
import sys
import threading

import pytest

from flowgate.card_commands import engine, repository, runner
from flowgate.infra.db import connection
from flowgate.infra.process import command_limits, command_queue, command_runs, memory_limit

pytestmark = [pytest.mark.area("card.settings")]

DEAD = "dead-instance#abc"
PY = shlex.quote(sys.executable)


@pytest.fixture
def store(migrated_sqlite_db, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper

    path = migrated_sqlite_db("card_command_recovery_f127_8.db")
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
    monkeypatch.setattr(engine, "get_store", thread_store)
    monkeypatch.setattr(memory_limit, "status", lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None})
    monkeypatch.setattr(command_limits, "budget_mb", lambda: (4096, "saved"))
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, 1024, 2))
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


@pytest.fixture
def card_runs(monkeypatch):
    """Card run records kept in memory (``repository`` reads / ends them); ``run_ended`` recorded."""
    rows: dict[str, dict] = {}
    ended: list[tuple] = []
    monkeypatch.setattr(repository, "left_running",
                        lambda: [dict(r) for r in rows.values() if r["status"] == repository.RUNNING])

    def finish_run(run_id, status, results, succeeded, stopped_at):
        rows[run_id].update(status=status, results=results)

    monkeypatch.setattr(repository, "finish_run", finish_run)
    monkeypatch.setattr(engine, "run_ended", lambda *args: ended.append(args))
    return rows, ended


def _card_run(rows: dict, n: int, status: str) -> str:
    run_id = f"cmdrun_{n}"
    results = runner.blank_results([{"command": "c", "cwd": ".", "on_failure": "stop", "timeout_seconds": 5}])
    results[0]["status"] = status
    rows[run_id] = {"command_run_id": run_id, "group_id": "flowgate.t.0001", "node_key": f"gn_{n}",
                    "status": repository.RUNNING, "succeeded": 0, "results": results}
    return run_id


def test_restart_with_two_running_and_two_waiting_card_commands(store, started, card_runs, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import proof

    rows, ended = card_runs
    ids = [_card_run(rows, n, runner.RUNNING) for n in range(4)]
    requests = [command_queue.enqueue("card", ["c"], tmp_path, source_ref=runner.source_ref(i)) for i in ids]
    assert command_queue.dispatch_once() == 2                   # the card line holds 2
    for row, slot in started:
        slot.release()
        store._execute("UPDATE command_runs SET lease_owner = ? WHERE run_id = ?", [DEAD, row["run_id"]])
    monkeypatch.setattr(proof, "owner_server_state",
                        lambda instance: proof.Proof(proof.ABSENT if instance == DEAD.partition("#")[0]
                                                     else proof.MATCH))
    host = command_queue._host()
    assert command_runs.running_count(host, "card") == 2       # the dead server's claims have not lapsed

    assert engine.cancel_left_requests() == 4                   # startup, before the queue starts
    assert command_runs.running_count(host, "card") == 0
    for request in requests:
        done = command_runs.get(request["run_id"])
        assert done["status"] in ("cancelled", "failed") and done["requeue_count"] == 0
    assert command_queue.dispatch_once() == 0                   # none starts again
    assert command_queue.maintain()["requeued"] == 0

    assert engine.recover() == 4
    assert all(r["status"] == repository.INTERRUPTED for r in rows.values())
    assert all(r["results"][0]["output_tail"] == runner.INTERRUPTED_TEXT for r in rows.values())
    assert [args[3] for args in ended] == [repository.INTERRUPTED] * 4
    assert command_runs.running_count(host, "card") == 0


def test_early_recovery_never_fences_a_live_claim(store, started, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import proof

    alive = command_queue.enqueue("card", ["c"], tmp_path, source_ref="card:cmdrun_a")
    own = command_queue.enqueue("card", ["d"], tmp_path, source_ref="card:cmdrun_b")
    assert command_queue.dispatch_once() == 2
    for row, slot in started:
        slot.release()
    store._execute("UPDATE command_runs SET lease_owner = ? WHERE run_id = ?", ["other-instance#x", alive["run_id"]])
    monkeypatch.setattr(proof, "owner_server_state", lambda instance: proof.Proof(proof.MATCH))
    for request in (alive, own):                               # another live server; this server's own claim
        command_queue.cancel_source(command_runs.get(request["run_id"])["source_ref"])
        row = command_runs.get(request["run_id"])
        assert row["status"] == "running" and row["cancel_requested"] is True
        assert not row["lease_owner"].startswith(command_runs.RECOVERING_PREFIX)


def test_card_requests_carry_their_run_and_an_interruption_is_worded(tmp_path, monkeypatch):
    seen, answers = [], iter([{"status": "failed", "error_code": command_queue.INTERRUPTED},
                              {"status": "failed", "error_code": command_queue.SPAWN_FAILED}])

    def fake_run(line, argv, cwd, **kwargs):
        seen.append((line, kwargs["source_ref"]))
        return next(answers)

    monkeypatch.setattr(command_queue, "run", fake_run)
    items = [{"command": f"{PY} -c pass", "cwd": ".", "on_failure": "continue", "timeout_seconds": 5}] * 2
    results = runner.blank_results(items)
    runner.run(items, results, tmp_path, lambda r, n: None, "", runner.source_ref("cmdrun_x"))
    assert seen == [("card", "card:cmdrun_x")] * 2
    assert results[0]["output_tail"] == runner.INTERRUPTED_TEXT
    assert results[0]["error_code"] == command_queue.INTERRUPTED
    assert results[1]["output_tail"] == "process owner unavailable"          # a spawn failure keeps its words


def test_a_card_command_whose_owner_went_away_is_interrupted(store, started, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import executor

    class Control:
        def cancel(self):
            pass

        def close(self):
            pass

    def owner_gone(*args, **kwargs):
        raise executor.OwnershipError("selfcheck_process_owner_unavailable")

    monkeypatch.setattr(executor, "spawn", lambda *args, **kwargs: (Control(), {}))
    monkeypatch.setattr(executor, "wait", owner_gone)
    monkeypatch.setattr(command_queue, "_settle_tree", lambda record: True)
    card = command_queue.enqueue("card", ["c"], tmp_path)
    ai = command_queue.enqueue("ai", ["a"], tmp_path)
    assert command_queue.dispatch_once() == 2
    for row, slot in list(started):
        command_queue._execute(row, slot)
    assert command_runs.get(card["run_id"])["error_code"] == command_queue.INTERRUPTED
    assert command_runs.get(ai["run_id"])["error_code"] == command_queue.SPAWN_FAILED      # other lines unchanged
