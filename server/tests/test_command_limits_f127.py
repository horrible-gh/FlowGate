"""F127-3: command execution limits per line (Self-check, AI command, card command).

- every line's CPU / RAM / concurrency comes from the System settings and applies at once;
- concurrency 0 refuses, a full line or a short RAM budget waits up to the limit;
- the old ``selfcheck_host_limit`` is merged into the Self-check line;
- the automatic budget of a 28 GiB server is 16 GiB;
- a command ended for its RAM is a failure that says so.
"""
from __future__ import annotations

import os
import threading
from datetime import date, timedelta

import pytest

from flowgate.account.settings.system import runtime_service, runtime_values
from flowgate.infra.process import command_limits, memory_limit

pytestmark = [pytest.mark.area("platform.settings"), pytest.mark.fast]

GIB = 1024 ** 3


class _Rows:
    def __init__(self):
        self.rows: dict[str, str] = {}

    def list_settings(self):
        return [{"setting_key": k, "setting_value": v} for k, v in self.rows.items()]

    def set_value(self, key, value, value_type="string", description=None, updated_by=None):
        self.rows[key] = value
        return {"setting_key": key, "setting_value": value}

    def delete(self, key):
        self.rows.pop(key, None)


@pytest.fixture()
def rows(monkeypatch):
    stand_in = _Rows()
    for name in ("list_settings", "set_value", "delete"):
        monkeypatch.setattr(runtime_values._db, name, getattr(stand_in, name))
    monkeypatch.setattr(runtime_service._connection, "get_store", lambda: object())
    monkeypatch.setattr(command_limits, "_store_readable", lambda: False)
    runtime_values.use_store_in_tests(True)
    yield stand_in
    runtime_values.use_store_in_tests(False)


@pytest.fixture(autouse=True)
def _environment_as_found():
    """Importing config mirrors .env keys into os.environ; leave the environment as it was."""
    before = dict(os.environ)
    yield
    for name in set(os.environ) - set(before):
        del os.environ[name]
    os.environ.update(before)


@pytest.fixture(autouse=True)
def _eight_processors(monkeypatch):
    from flowgate.delivery.report.self_check import policy
    monkeypatch.setattr(policy, "processor_ids", lambda: list(range(8)))
    monkeypatch.delenv("FLOWGATE_SELFCHECK_HOST_LIMIT", raising=False)
    monkeypatch.setattr(command_limits, "_peaks", {})
    monkeypatch.setattr(command_limits, "_memory_ledger", command_limits._MemoryLedger())


def _ram(enforced: bool, monkeypatch) -> None:
    monkeypatch.setattr(memory_limit, "status",
                        lambda: {"enforced": enforced, "mechanism": "cgroup_v2" if enforced else None, "reason": None})


def test_defaults_are_the_conservative_values():
    assert command_limits.limits("selfcheck") == command_limits.LineLimits("selfcheck", 2, 3072, 2)
    assert command_limits.limits("ai") == command_limits.LineLimits("ai", 2, 3072, 2)
    assert command_limits.limits("card") == command_limits.LineLimits("card", 1, 2048, 2)
    with pytest.raises(ValueError):
        command_limits.limits("python")


def test_saved_values_apply_at_once_and_cpu_stays_inside_the_processors(rows):
    runtime_service.save({"command_ai_cpu": 4, "command_ai_ram_mb": 1024, "command_card_concurrency": 0})
    assert command_limits.limits("ai") == command_limits.LineLimits("ai", 4, 1024, 2)
    assert command_limits.limits("card").concurrency == 0
    with pytest.raises(runtime_values.InvalidValue) as refused:
        runtime_service.save({"command_card_cpu": 9})
    assert (refused.value.code, refused.value.params) == ("above_max", {"max": 8})
    runtime_service.save({"command_ai_cpu": None})
    assert command_limits.limits("ai").cpu == 2


def test_the_old_selfcheck_host_limit_becomes_the_selfcheck_concurrency(rows):
    from flowgate.delivery.report.self_check import policy
    rows.rows["selfcheck_host_limit"] = "6"                 # saved before F127-3
    runtime_values.invalidate()
    assert command_limits.limits("selfcheck").concurrency == 3   # three runs of two processors
    assert policy.host_capacity() == (6, 1)
    runtime_service.save({"selfcheck_host_limit": 2})
    assert rows.rows == {"command_selfcheck_concurrency": "1"}
    assert policy.host_capacity() == (2, 1)
    runtime_service.save({"command_selfcheck_cpu": 3, "command_selfcheck_concurrency": 2})
    assert policy.host_capacity() == (6, 1)
    described = {item["key"]: item for item in runtime_service.describe()["items"]}
    assert described["selfcheck_host_limit"]["value"] == 6


def test_the_automatic_budget_of_a_28_gib_server_is_16_gib(rows):
    assert command_limits.budget_auto_mb(28 * GIB) == 16384
    assert command_limits.budget_auto_mb(2 * GIB) == 1024        # never under 1 GiB
    runtime_service.save({"command_ram_budget_mb": 8000})
    assert command_limits.budget_mb() == (8000, "saved")
    runtime_service.save({"command_ram_budget_mb": 0})
    assert command_limits.budget_mb()[1] == "auto"


def test_concurrency_zero_refuses_and_a_full_line_waits_up_to_the_limit(rows, monkeypatch):
    _ram(False, monkeypatch)
    runtime_service.save({"command_card_concurrency": 0})
    with pytest.raises(command_limits.LimitRefused) as refused:
        command_limits.acquire("card", wait_sec=5)
    assert refused.value.code("command") == "command_disabled"
    runtime_service.save({"command_card_concurrency": 1})
    first = command_limits.acquire("card", wait_sec=0)
    try:
        with pytest.raises(command_limits.LimitRefused) as refused:
            command_limits.acquire("card", wait_sec=0.2)
        assert refused.value.reason == command_limits.WAIT_EXPIRED
        with pytest.raises(command_limits.LimitRefused) as refused:
            command_limits.acquire("card", wait_sec=5, cancelled=lambda: "stopped")
        assert (refused.value.reason, refused.value.detail) == (command_limits.CANCELLED, "stopped")
        assert command_limits.status()["lines"][2]["running"] == 1
    finally:
        first.release()
        first.release()                                       # twice is harmless
    second = command_limits.acquire("card", wait_sec=0)
    second.release()


def test_a_waiting_command_starts_when_the_slot_is_given_back(rows, monkeypatch):
    _ram(False, monkeypatch)
    runtime_service.save({"command_ai_concurrency": 1})
    first = command_limits.acquire("ai", wait_sec=0)
    got = []
    waiter = threading.Thread(target=lambda: got.append(command_limits.acquire("ai", wait_sec=5)))
    waiter.start()
    first.release()
    waiter.join(5)
    assert len(got) == 1
    got[0].release()


def test_the_ram_budget_is_taken_and_given_back(rows, monkeypatch):
    _ram(True, monkeypatch)
    runtime_service.save({"command_ram_budget_mb": 4096, "command_ai_ram_mb": 3072, "command_ai_concurrency": 4})
    first = command_limits.acquire("ai", wait_sec=0)
    assert first.ram_mb == 3072 and command_limits.status()["budget"]["reserved_mb"] == 3072
    with pytest.raises(command_limits.LimitRefused) as refused:
        command_limits.acquire("ai", wait_sec=0.2)              # 3072 + 3072 > 4096
    assert refused.value.reason == command_limits.WAIT_EXPIRED
    first.release()
    assert command_limits.status()["budget"]["reserved_mb"] == 0
    runtime_service.save({"command_ai_ram_mb": 8192})
    with pytest.raises(command_limits.LimitRefused) as refused:
        command_limits.acquire("ai", wait_sec=5)                # more than the whole budget: at once
    assert refused.value.code("chat_command") == "chat_command_ram_over_budget"


def test_without_a_ram_ceiling_the_budget_is_not_used(rows, monkeypatch):
    _ram(False, monkeypatch)
    runtime_service.save({"command_ram_budget_mb": 1024, "command_ai_ram_mb": 3072})
    slot = command_limits.acquire("ai", wait_sec=0)
    try:
        assert slot.ram_mb == 0 and slot.memory_limit_bytes() is None and slot.cgroup_path() is None
    finally:
        slot.release()


def test_the_seven_day_peak_keeps_the_highest_of_the_last_seven_days(monkeypatch):
    monkeypatch.setattr(command_limits, "_store_readable", lambda: False)
    today = date(2026, 12, 2)
    command_limits.record_peak("ai", 900, today - timedelta(days=8))
    command_limits.record_peak("ai", 500, today - timedelta(days=2))
    command_limits.record_peak("ai", 300, today)
    assert command_limits.peak_7d("ai", today) == 500
    assert command_limits.peak_7d("card", today) is None


def test_status_and_settings_answer_every_line(rows, monkeypatch):
    _ram(False, monkeypatch)
    monkeypatch.setattr(command_limits, "_selfcheck_counts", lambda waiting_refs: (1, 4))
    state = command_limits.status()
    assert [line["line"] for line in state["lines"]] == ["selfcheck", "ai", "card", "test"]
    assert state["lines"][0]["running"] == 1 and state["lines"][0]["waiting"] == 4
    assert state["ram_limit"]["enforced"] is False and state["budget"]["applied"] is False
    assert state["budget"]["limit_total_mb"] == 3072 * 2 + 3072 * 2 + 2048 * 2 + 3072 * 1
    screen = runtime_service.describe_command_limits()
    assert screen["lines"][2]["cpu"]["value"] == 1 and screen["lines"][2]["cpu"]["max"] == 8
    assert screen["selfcheck"]["serial_reserve"]["value"] == 1
    with pytest.raises(runtime_values.InvalidValue):
        runtime_service.save_command_limits({"retry_max_attempts": 3})


def test_a_card_command_over_its_ram_ends_with_the_memory_message(monkeypatch, tmp_path):
    from flowgate.card_commands import runner
    from flowgate.delivery.report.self_check import executor
    _ram(False, monkeypatch)

    class Control:
        def close(self):
            pass

    monkeypatch.setattr(executor, "spawn", lambda argv, cwd, env, timeout, run_id: (Control(), {}))
    monkeypatch.setattr(executor, "wait", lambda control, timeout, cancelled: executor.ExecutionResult(
        -9, False, False, "partial output", "", memory_exceeded=True))
    code, timed_out, text, error = runner._run_one(["x"], tmp_path, dict(os.environ), 5)
    assert (code, timed_out, error) == (-9, False, "command_memory_exceeded")
    assert text.endswith(command_limits.MEMORY_EXCEEDED_TEXT + " (RAM 2048 MB)")


def test_a_selfcheck_run_waiting_for_ram_counts_once_as_waiting(rows, monkeypatch):
    _ram(True, monkeypatch)
    runtime_service.save({"command_ram_budget_mb": 4096, "command_ai_ram_mb": 3072, "command_selfcheck_ram_mb": 3072})
    asked = []

    def counts(waiting_refs):
        asked.append(sorted(waiting_refs))
        return 2 - len(waiting_refs), 0             # two claimed runs on the host, minus those waiting

    monkeypatch.setattr(command_limits, "_selfcheck_counts", counts)
    held = command_limits.acquire("ai", wait_sec=0)
    outcome = []

    def wait_for_ram():
        try:
            command_limits.acquire("selfcheck", count_concurrency=False, ref="run-waiting", wait_sec=1.5).release()
            outcome.append("admitted")
        except command_limits.LimitRefused as refused:
            outcome.append(refused.reason)

    waiter = threading.Thread(target=wait_for_ram)
    waiter.start()
    try:
        for _ in range(50):
            if command_limits.status()["lines"][0]["waiting"] == 1:
                break
            threading.Event().wait(0.02)
        selfcheck = command_limits.status()["lines"][0]
        assert (selfcheck["running"], selfcheck["waiting"]) == (1, 1)   # not running and waiting at once
        assert asked[-1] == ["run-waiting"]
    finally:
        waiter.join(5)
        held.release()
    assert outcome == [command_limits.WAIT_EXPIRED]
    assert command_limits.status()["lines"][0]["waiting"] == 0


def test_host_active_runs_leaves_out_the_runs_waiting_for_ram(monkeypatch):
    from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
    seen = []

    class Store:
        def _fetch_one(self, sql, params):
            seen.append((sql, list(params)))
            return {"n": 3}

    monkeypatch.setattr(db_runs, "get_store", lambda: Store())
    assert db_runs.host_active_runs("node-a", exclude=["r2", "r1", "r2"]) == 3
    sql, params = seen[-1]
    assert "self_check_run_id NOT IN (?, ?)" in sql and params == ["node-a", "r1", "r2"]
    db_runs.host_active_runs("node-a")
    assert "NOT IN" not in seen[-1][0]


def test_the_ram_wait_spends_what_is_left_of_the_queue_wait(monkeypatch):
    from datetime import datetime as _dt

    from flowgate.delivery.report.self_check import queue
    from flowgate.infra.db.connection import now_iso
    monkeypatch.setattr(queue, "wait_limit_sec", lambda: 1800)
    since = (_dt.fromisoformat(now_iso()) - timedelta(seconds=1700)).isoformat(timespec="seconds")
    assert 95 <= queue.wait_left_sec({"enqueued_at": since}) <= 100     # 1700 s already spent in the queue
    gone = (_dt.fromisoformat(now_iso()) - timedelta(seconds=4000)).isoformat(timespec="seconds")
    assert queue.wait_left_sec({"enqueued_at": gone}) == 0
    assert queue.wait_left_sec({"enqueued_at": None}) == 1800


class _Job:
    """A Windows Job owner stand-in: ``hits`` answers memory_limit_hit in turn."""

    def __init__(self, hits, applied=True, peak=0):
        self.memory_limit_applied = applied
        self._hits = list(hits)
        self.peak = peak
        self.asked = []

    def memory_limit_hit(self, timeout_ms=0):
        self.asked.append(timeout_ms)
        if timeout_ms:
            threading.Event().wait(0.02)         # the real call waits on the completion port
        return self._hits.pop(0) if self._hits else False

    def memory_peak(self):
        return self.peak


class _Control:
    def __init__(self, owner):
        self.owner = owner
        self.cancelled = 0

    def cancel(self):
        self.cancelled += 1
        return True


def _slot(ram_mb=2048):
    return command_limits.Slot(command_limits.LineLimits("card", 1, ram_mb, 2), ram_mb, True, True)


def test_windows_the_job_breach_message_ends_the_job_and_marks_the_command():
    job = _Job([False, True])
    control = _Control(job)
    slot = _slot()
    slot.start_monitor(control)
    for _ in range(100):
        if control.cancelled:
            break
        threading.Event().wait(0.02)
    assert control.cancelled == 1 and slot.collect(control) is True
    assert job.asked[0] > 0                      # waits on the completion port


def test_windows_a_breach_posted_before_the_first_look_is_still_judged():
    job = _Job([True])
    assert _slot().collect(_Control(job)) is True and job.asked == [0]


def test_windows_a_peak_near_the_ceiling_without_a_breach_is_not_over():
    job = _Job([], peak=2048 * command_limits.MIB)      # at the ceiling, no breach message
    control = _Control(job)
    slot = _slot()
    slot.start_monitor(control)
    threading.Event().wait(0.3)
    assert slot.collect(control) is False and control.cancelled == 0


def test_a_ram_ceiling_that_fails_at_the_spawn_gives_the_ram_back(rows, monkeypatch):
    _ram(True, monkeypatch)
    runtime_service.save({"command_ram_budget_mb": 4096, "command_card_ram_mb": 2048})
    slot = command_limits.acquire("card", wait_sec=0)
    try:
        assert command_limits.status()["budget"]["reserved_mb"] == 2048
        slot.drop_ram("job_memory_limit_failed")
        assert slot.memory_limit_bytes() is None and command_limits.status()["budget"]["reserved_mb"] == 0
        assert memory_limit._state["reason"] == "job_memory_limit_failed"
    finally:
        slot.release()
        memory_limit.reset()


def test_windows_status_says_why_when_a_job_ceiling_cannot_be_set(monkeypatch):
    from types import SimpleNamespace

    from flowgate.infra.process import process_runner
    monkeypatch.setattr(memory_limit, "os", SimpleNamespace(name="nt", environ={}))
    monkeypatch.setattr(process_runner, "probe_job_memory_limit", lambda: "job_memory_limit_failed")
    memory_limit.reset()
    try:
        assert memory_limit.status() == {"enforced": False, "mechanism": None, "reason": "job_memory_limit_failed"}
        memory_limit.reset()
        monkeypatch.setattr(process_runner, "probe_job_memory_limit", lambda: None)
        assert memory_limit.status() == {"enforced": True, "mechanism": "job_object", "reason": None}
    finally:
        memory_limit.reset()
