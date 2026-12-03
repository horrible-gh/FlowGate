"""F127-5: one command queue (``command_runs``) and its controller.

- A registered command is stored; the controller starts it only inside the line's concurrency and
  the RAM budget, the rest stay queued and start when room frees up.
- Oldest first across lines: the heads are compared again after every start; a full line is
  passed over, the RAM budget is not taken by a younger request.
- Restart (Self-check release rule): the owning server is judged first; a claim that lapsed before
  any spawn stamp goes back to the queue; a stamped run is ended (never run again) only once its
  tree is proved empty; a cancel asked meanwhile ends it cancelled.
- Cancel, refused line, wait limit; the status lists per line and state; a real command run.
- F127-6: room is counted from the queue rows (no ledger), one place per process (a test run's
  service holds one); a Self-check run is admitted by the controller (``selfcheck_slot``: the
  ``selfcheck`` line's concurrency shared with TR approval requests, and the RAM budget) and
  started by it (``spawn_selfcheck``).
"""
from __future__ import annotations

import os
import sys
import threading

import pytest

from flowgate.infra.db import connection
from flowgate.infra.process import command_limits, command_queue, command_runs, memory_limit

pytestmark = [pytest.mark.area("platform.settings")]

BUDGET_MB, LINE_RAM_MB = 4096, 3072


@pytest.fixture
def store(migrated_sqlite_db, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper

    path = migrated_sqlite_db("command_queue_f127.db")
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
    from flowgate.delivery.report.repository import tr_self_check_runs
    monkeypatch.setattr(tr_self_check_runs, "get_store", thread_store)
    monkeypatch.setattr(memory_limit, "status", lambda: {"enforced": True, "mechanism": "cgroup_v2", "reason": None})
    monkeypatch.setattr(command_limits, "budget_mb", lambda: (BUDGET_MB, "saved"))
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, LINE_RAM_MB, 1))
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
    """The controller claims and admits as in the server; the process start is recorded instead."""
    runs: list[tuple[dict, object]] = []
    monkeypatch.setattr(command_queue, "_start_run", lambda row, slot: runs.append((row, slot)))
    return runs


def _end(row: dict, slot) -> None:
    command_runs.finish(row["run_id"], row["lease_owner"], command_runs.COMPLETED, exit_code=0)
    slot.release()


def _line(state: dict, name: str) -> dict:
    return next(line for line in state["lines"] if line["line"] == name)


def test_queued_until_the_line_has_room(store, started, tmp_path):
    first = command_queue.enqueue("ai", ["tool", "one"], tmp_path)
    second = command_queue.enqueue("ai", ["tool", "two"], tmp_path)
    assert command_runs.get(first["run_id"])["status"] == "queued"
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(first["run_id"])["status"] == "running"
    assert command_runs.get(second["run_id"])["status"] == "queued"

    ai = _line(command_limits.status(), "ai")
    assert ai["running"] == 1 and ai["waiting"] == 1
    assert [i["request_id"] for i in ai["queue"]["running"]] == [first["run_id"]]
    waiting = ai["queue"]["waiting"]
    assert [i["request_id"] for i in waiting] == [second["run_id"]]
    assert waiting[0]["summary"] == "tool two" and waiting[0]["status"] == "queued" and waiting[0]["enqueued_at"]

    assert command_queue.dispatch_once() == 0          # line full: stays queued
    _end(*started[0])
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(second["run_id"])["status"] == "running"
    _end(*started[1])


def test_budget_holds_across_lines(store, started, tmp_path):
    ai = command_queue.enqueue("ai", ["a"], tmp_path)
    card = command_queue.enqueue("card", ["c"], tmp_path)
    assert command_queue.dispatch_once() == 1           # 3072 + 3072 > 4096
    assert command_runs.get(ai["run_id"])["status"] == "running"
    assert command_runs.get(card["run_id"])["status"] == "queued"
    _end(*started[0])
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(card["run_id"])["status"] == "running"
    _end(*started[1])


def test_restart_keeps_queued_and_requeues_a_lapsed_claim(store, started, tmp_path):
    row = command_queue.enqueue("test", ["t"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[0]
    slot.release()                                      # the instance stopped
    store._execute("UPDATE command_runs SET lease_until = ? WHERE run_id = ?",
                   [command_runs.stamp(-120), row["run_id"]])
    assert command_queue.maintain()["requeued"] == 1
    again = command_runs.get(row["run_id"])
    assert again["status"] == "queued" and again["lease_owner"] is None
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(row["run_id"])["status"] == "running"
    _end(*started[1])


def test_cancel_refused_line_and_wait_limit(store, started, tmp_path, monkeypatch):
    waiting = command_queue.enqueue("card", ["x"], tmp_path)
    assert command_queue.cancel(waiting["run_id"])["status"] == "cancelled"

    old = command_queue.enqueue("card", ["y"], tmp_path)
    store._execute("UPDATE command_runs SET enqueued_at = ? WHERE run_id = ?",
                   [command_runs.stamp(-7200), old["run_id"]])
    monkeypatch.setattr(command_limits, "wait_limit_sec", lambda: 60)
    assert command_queue.maintain()["expired"] == 1
    assert command_runs.get(old["run_id"])["error_code"] == command_queue.WAIT_EXPIRED

    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, LINE_RAM_MB, 0))
    refused = command_queue.enqueue("ai", ["z"], tmp_path)
    assert refused["status"] == "failed" and refused["error_code"] == command_queue.DISABLED
    assert started == []


def test_a_real_command_runs_and_the_caller_waits(store, tmp_path, monkeypatch):
    monkeypatch.setattr(memory_limit, "status", lambda: {"enforced": False, "mechanism": None, "reason": "test"})
    row = command_queue.enqueue("ai", [sys.executable, "-c", "print('queued hello')"], tmp_path,
                                timeout_seconds=30)
    assert command_queue.dispatch_once() == 1
    done = command_queue.wait(row["run_id"], timeout_sec=30)
    assert done["status"] == "completed", done
    assert done["exit_code"] == 0 and "queued hello" in (done["stdout_tail"] or "")
    assert done["memory_exceeded"] is False and done["finished_at"]


def _limits(ai_concurrency: int, ram_mb: int):
    return lambda line: command_limits.LineLimits(line, 1, ram_mb, ai_concurrency if line == "ai" else 1)


def test_the_oldest_head_of_all_lines_is_compared_after_every_start(store, started, tmp_path, monkeypatch):
    # AI may run two at once, the budget holds two commands: the older card request goes before
    # the second AI request.
    monkeypatch.setattr(command_limits, "limits", _limits(2, 2048))
    ai1 = command_queue.enqueue("ai", ["a1"], tmp_path)
    card = command_queue.enqueue("card", ["c"], tmp_path)
    ai2 = command_queue.enqueue("ai", ["a2"], tmp_path)
    assert command_queue.dispatch_once() == 2
    assert command_runs.get(ai1["run_id"])["status"] == "running"
    assert command_runs.get(card["run_id"])["status"] == "running"
    assert command_runs.get(ai2["run_id"])["status"] == "queued"
    for row, slot in started:
        _end(row, slot)


def test_a_full_line_is_passed_over_but_ram_is_kept_for_the_oldest(store, started, tmp_path, monkeypatch):
    monkeypatch.setattr(command_limits, "limits", _limits(1, 2048))
    ai1 = command_queue.enqueue("ai", ["a1"], tmp_path)
    ai2 = command_queue.enqueue("ai", ["a2"], tmp_path)
    card = command_queue.enqueue("card", ["c"], tmp_path)
    assert command_queue.dispatch_once() == 2          # ai line full -> the card request starts
    assert command_runs.get(ai2["run_id"])["status"] == "queued"
    assert command_runs.get(card["run_id"])["status"] == "running"
    for row, slot in started:
        _end(row, slot)
    started.clear()

    # The oldest head waits for RAM: a younger request of another line does not take it.
    monkeypatch.setattr(command_limits, "limits", _limits(2, 2048))
    blocker = command_queue.enqueue("selfcheck", ["sc"], tmp_path)   # TR approval line: 2048 of 4096
    assert command_queue.dispatch_once() == 2           # ai2 (older), then the blocker
    assert command_runs.get(ai2["run_id"])["status"] == "running"
    assert command_runs.get(blocker["run_id"])["status"] == "running"
    held = command_queue.enqueue("ai", ["a3"], tmp_path)
    young = command_queue.enqueue("test", ["t"], tmp_path)
    assert command_queue.dispatch_once() == 0
    assert command_runs.get(held["run_id"])["status"] == "queued"
    assert command_runs.get(young["run_id"])["status"] == "queued"
    assert command_limits.status()["budget"]["reserved_mb"] == 4096
    for row, slot in started:
        _end(row, slot)


def _lapse(store, run_id: str, **fields) -> None:
    sets = ", ".join(f"{key} = ?" for key in ("lease_until", *fields))
    store._execute(f"UPDATE command_runs SET {sets} WHERE run_id = ?",
                   [command_runs.stamp(-120), *fields.values(), run_id])


def test_recovery_keeps_a_run_whose_worker_or_server_is_alive(store, started, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import proof

    row = command_queue.enqueue("ai", ["a"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[0]
    _lapse(store, row["run_id"])
    command_queue._local_runs.add(row["run_id"])        # this server's worker still drives it
    try:
        assert command_queue.maintain()["kept"] == 1
    finally:
        command_queue._local_runs.discard(row["run_id"])
    assert command_runs.get(row["run_id"])["lease_owner"] == claimed["lease_owner"]

    # Another server owns it: alive -> untouched; not provable -> held with the reason, not fenced.
    _lapse(store, row["run_id"], lease_owner="other-instance#abc")
    monkeypatch.setattr(proof, "owner_server_state", lambda instance: proof.Proof(proof.MATCH))
    assert command_queue.maintain()["kept"] == 1
    monkeypatch.setattr(proof, "owner_server_state",
                        lambda instance: proof.Proof(proof.UNKNOWN, proof.OWNER_SERVER_UNPROVEN))
    assert command_queue.maintain()["held"] == 1
    held = command_runs.get(row["run_id"])
    assert held["status"] == "running" and held["lease_owner"] == "other-instance#abc"
    assert held["recovery_reason"] == proof.OWNER_SERVER_UNPROVEN
    slot.release()


def test_a_fenced_worker_can_no_longer_stamp_a_spawn(store, started, tmp_path):
    row = command_queue.enqueue("card", ["c"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[0]
    slot.release()
    _lapse(store, row["run_id"])
    fenced = command_runs.fence(row["run_id"], claimed["lease_owner"])
    assert fenced["lease_owner"] == command_runs.RECOVERING_PREFIX + claimed["lease_owner"]
    assert not command_runs.mark_spawn_started(row["run_id"], claimed["lease_owner"], "posix_supervisor", "{}")
    assert not command_runs.record_process(row["run_id"], claimed["lease_owner"], {"target_pid": 1})
    assert command_runs.finish(row["run_id"], claimed["lease_owner"], command_runs.COMPLETED) is None


@pytest.mark.skipif(not sys.platform.startswith("linux") or not os.path.isdir("/proc"),
                    reason="the run marker scan proves an empty tree on Linux only")
def test_a_started_run_is_ended_not_run_again(store, started, tmp_path):
    from flowgate.delivery.report.self_check import proof

    row = command_queue.enqueue("test", ["t"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[0]
    assert command_runs.mark_spawn_started(row["run_id"], claimed["lease_owner"], "posix_supervisor",
                                           proof.owner_marker(row["run_id"]))
    slot.release()                                      # the server stopped after the spawn stamp
    _lapse(store, row["run_id"])
    assert command_queue.maintain()["ended"] == 1        # no process carries the run's marker
    done = command_runs.get(row["run_id"])
    assert done["status"] == "failed" and done["error_code"] == command_queue.INTERRUPTED
    assert done["requeue_count"] == 0
    assert command_queue.dispatch_once() == 0


def test_a_cancel_asked_before_recovery_ends_cancelled(store, started, tmp_path):
    row = command_queue.enqueue("ai", ["a"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[0]
    slot.release()
    assert command_queue.cancel(row["run_id"])["cancel_requested"] is True    # running: asked
    _lapse(store, row["run_id"])
    out = command_queue.maintain()
    assert out["requeued"] == 0 and out["ended"] == 1
    done = command_runs.get(row["run_id"])
    assert done["status"] == "cancelled" and done["error_code"] == command_queue.CANCELLED

    # A cancel that lands after recovery read the row: the requeue refuses it, the end is cancelled.
    other = command_queue.enqueue("ai", ["b"], tmp_path)
    assert command_queue.dispatch_once() == 1
    claimed, slot = started[1]
    slot.release()
    _lapse(store, other["run_id"])
    fenced = command_runs.fence(other["run_id"], claimed["lease_owner"])
    assert command_runs.request_cancel(other["run_id"])
    assert command_runs.requeue(other["run_id"], fenced["lease_owner"]) is None
    ended = command_runs.finish_recovered(other["run_id"], fenced["lease_owner"],
                                          command_queue.INTERRUPTED, command_queue.CANCELLED)
    assert ended["status"] == "cancelled"


def test_status_lists_are_read_per_line_and_state(store, started, tmp_path):
    ai = [command_queue.enqueue("ai", [f"a{i}"], tmp_path) for i in range(command_runs.LIST_LIMIT + 5)]
    card = command_queue.enqueue("card", ["c"], tmp_path)
    store._execute("UPDATE command_runs SET enqueued_at = ? WHERE cmd_line = 'ai'", [command_runs.stamp(-600)])
    small = command_queue.lists(limit=5)                # 55 older AI rows never hide the card request
    assert [i["request_id"] for i in small["card"]["waiting"]] == [card["run_id"]]
    assert [i["request_id"] for i in small["ai"]["waiting"]] == [r["run_id"] for r in ai[:5]]
    lines = command_queue.lists()
    waiting = lines["ai"]["waiting"]
    assert len(waiting) == command_runs.LIST_LIMIT
    assert [i["request_id"] for i in waiting] == [r["run_id"] for r in ai[:command_runs.LIST_LIMIT]]
    state = command_limits.status()
    for line in state["lines"]:
        for key in ("waiting", "running"):
            items = line["queue"][key]
            assert len(items) <= command_runs.LIST_LIMIT
            assert items == sorted(items, key=lambda i: (i["enqueued_at"] is None, i["enqueued_at"] or ""))


def test_a_test_run_service_holds_one_place_on_the_line(store, started, tmp_path, monkeypatch):
    # Concurrency 1: a running service holds the test line; the same run's case waits for it.
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, 1024, 1))
    service = command_queue.enqueue("test", ["serve"], tmp_path)
    assert command_queue.dispatch_once() == 1
    case = command_queue.enqueue("test", ["case"], tmp_path)
    assert command_queue.dispatch_once() == 0
    assert command_runs.get(case["run_id"])["status"] == "queued"
    assert command_runs.running_count(command_queue._host(), "test") == 1
    for row, slot in started:
        _end(row, slot)
    started.clear()
    assert command_runs.get(service["run_id"])["status"] == "completed"
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(case["run_id"])["status"] == "running"
    for row, slot in started:
        _end(row, slot)


def _selfcheck_rows(monkeypatch) -> dict[str, int | None]:
    """Self-check runs' ``command_ram_mb`` by run id (an active run admitted = a value set)."""
    taken: dict[str, int | None] = {}
    monkeypatch.setattr(command_queue, "_set_selfcheck_ram", lambda run_id, ram: taken.__setitem__(run_id, ram))
    monkeypatch.setattr(command_queue, "_selfcheck_reserved_mb", lambda host: sum(v or 0 for v in taken.values()))
    monkeypatch.setattr(command_queue, "_selfcheck_admitted",
                        lambda host, exclude=None: sum(1 for k, v in taken.items() if v is not None and k != exclude))
    return taken


def test_a_selfcheck_run_takes_its_ram_through_the_controller(store, started, tmp_path, monkeypatch):
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, LINE_RAM_MB, 2))
    taken = _selfcheck_rows(monkeypatch)
    first = command_queue.selfcheck_slot("scr_1", wait_sec=0)
    assert taken == {"scr_1": LINE_RAM_MB} and first.ram_mb == LINE_RAM_MB
    with pytest.raises(command_queue.Refused) as refused:          # 3072 + 3072 > 4096
        command_queue.selfcheck_slot("scr_2", wait_sec=0.3)
    assert refused.value.reason == command_limits.WAIT_EXPIRED
    with pytest.raises(command_queue.Refused) as refused:
        command_queue.selfcheck_slot("scr_2", wait_sec=5, cancelled=lambda: "lease_lost")
    assert (refused.value.reason, refused.value.detail) == (command_limits.CANCELLED, "lease_lost")
    queued = command_queue.enqueue("ai", ["a"], tmp_path)
    assert command_queue.dispatch_once() == 0                       # the budget is the Self-check run's
    first.release()
    assert taken["scr_1"] == 0
    assert command_queue.dispatch_once() == 1
    assert command_runs.get(queued["run_id"])["ram_mb"] == LINE_RAM_MB
    for row, slot in started:
        _end(row, slot)


def test_selfcheck_runs_and_tr_approval_share_one_concurrency(store, started, tmp_path, monkeypatch):
    # Self-check line: concurrency 1, RAM never short. A running TR approval request keeps a
    # Self-check run waiting, and an admitted Self-check run keeps the next request queued.
    monkeypatch.setattr(command_limits, "limits", lambda line: command_limits.LineLimits(line, 1, 1024, 1))
    taken = _selfcheck_rows(monkeypatch)
    approval = command_queue.enqueue("selfcheck", ["validate"], tmp_path)
    assert command_queue.dispatch_once() == 1
    with pytest.raises(command_queue.Refused) as refused:
        command_queue.selfcheck_slot("scr_1", wait_sec=0.3)
    assert refused.value.reason == command_limits.WAIT_EXPIRED and taken == {"scr_1": None}
    for row, slot in started:
        _end(row, slot)
    started.clear()
    assert command_runs.get(approval["run_id"])["status"] == "completed"
    slot = command_queue.selfcheck_slot("scr_1", wait_sec=0)
    assert taken == {"scr_1": 1024}
    later = command_queue.enqueue("selfcheck", ["validate"], tmp_path)
    assert command_queue.dispatch_once() == 0
    assert command_runs.get(later["run_id"])["status"] == "queued"
    slot.release()
    taken.pop("scr_1")                                              # the run ended
    assert command_queue.dispatch_once() == 1
    for row, slot in started:
        _end(row, slot)


def test_only_the_admitted_selfcheck_run_is_started_by_the_controller(store, tmp_path, monkeypatch):
    from flowgate.delivery.report.self_check import executor
    _selfcheck_rows(monkeypatch)
    spawned = []
    monkeypatch.setattr(executor, "spawn", lambda argv, cwd, env, timeout, run_id, **kw: spawned.append(
        (argv, run_id, kw["slot"], kw.get("cpu_limit"))) or ("control", {}))
    slot = command_queue.selfcheck_slot("scr_1", wait_sec=0)
    with pytest.raises(command_queue.QueueError):
        command_queue.spawn_selfcheck(slot, ["pytest"], tmp_path, {}, 5, "scr_2")
    assert command_queue.spawn_selfcheck(slot, ["pytest"], tmp_path, {}, 5, "scr_1", cpu_limit=2) == ("control", {})
    assert spawned == [(["pytest"], "scr_1", slot, 2)]
    slot.release()
