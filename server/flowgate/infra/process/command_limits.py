"""Command execution limits (F127-1 R1, F127-3).

Every command FlowGate starts belongs to one line, named by where it was started -- never by the
program or its language:

- ``selfcheck``: TR Self-check runs (``delivery.report.self_check``)
- ``ai``: commands an AI asks for while it works (run_command / chat-commands)
- ``card``: card command lists (``card_commands``)
- ``test``: test cards (F127-5)

Each line has a CPU count, a RAM ceiling and a concurrency per command (0 = refused, 1 = one at a
time). The ceilings cover the command and every process under it (``executor.spawn``: the
processor set / Job affinity for CPU, ``memory_limit`` for RAM). The server has one command RAM
budget: a command takes its line's RAM from it when it starts and gives it back when it ends; a
command that finds its line full or the budget short waits, up to the line's wait limit.

Values are read from the System settings on every admission (``runtime_values``), so a saved value
applies to the next command without a restart. Where no RAM ceiling can be set
(``memory_limit.status()``), CPU and concurrency still apply and the budget is not used.

Admission, the RAM budget and the running / waiting counts belong to the server, not to one
server process: every instance of the server takes and gives back its slots in one shared ledger
(``command_slots``, keyed by ``instance_registry.node_key``). The Self-check line's concurrency and
CPU are enforced by its queue (``tr_self_check_runs``); it only takes RAM through the ledger.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from flowgate.infra.process import memory_limit

_log = logging.getLogger(__name__)

SELFCHECK, AI, CARD, TEST = "selfcheck", "ai", "card", "test"
LINES = (SELFCHECK, AI, CARD, TEST)
MIB = 1024 * 1024
GIB = 1024 * MIB
FIELDS = ("cpu", "ram_mb", "concurrency")
BUDGET_KEY = "command_ram_budget_mb"
WAIT_KEY = "command_wait_sec"
PEAK_KEY = "command_peak_{line}"
PEAK_DAYS = 7
MONITOR_SEC = 1.0
POLL_SEC = 0.5

# Automatic budget: the server's RAM minus the OS (10 %), llama-server (25 %) and FlowGate (2 GiB),
# rounded down to 256 MiB, at least 1 GiB. A 28 GiB server gets 16 GiB.
AUTO_SHARE = 0.65
AUTO_FLOWGATE = 2 * GIB
AUTO_STEP_MB = 256
AUTO_MIN_MB = 1024

# Refusal reasons; ``LimitRefused.code(prefix)`` makes the stored error code.
DISABLED = "disabled"
WAIT_EXPIRED = "wait_expired"
OVER_BUDGET = "ram_over_budget"
CANCELLED = "cancelled"
MEMORY_EXCEEDED = "memory_exceeded"
MEMORY_EXCEEDED_TEXT = "메모리 초과로 중단"
REFUSAL_TEXT = {
    DISABLED: "명령 실행 금지 (동시 실행 0)",
    WAIT_EXPIRED: "명령 실행 대기 시간 초과",
    OVER_BUDGET: "RAM 상한이 명령 RAM 예산보다 큼",
    CANCELLED: "대기 중 취소",
}


def memory_note(slot: "Slot | None") -> str:
    """The line a result carries when its command went over its RAM ceiling."""
    return MEMORY_EXCEEDED_TEXT if slot is None else f"{MEMORY_EXCEEDED_TEXT} (RAM {slot.limits.ram_mb} MB)"


def key(line: str, field: str) -> str:
    return f"command_{line}_{field}"


class LimitRefused(Exception):
    """A command that may not start: its line is refused (concurrency 0), its RAM is more than
    the whole budget, it waited past the limit, or it was cancelled while waiting (``detail`` then
    carries the caller's cancel reason)."""

    def __init__(self, reason: str, detail: str | None = None):
        super().__init__(detail or reason)
        self.reason, self.detail = reason, detail

    @property
    def text(self) -> str:
        return REFUSAL_TEXT.get(self.reason, self.reason)

    def code(self, prefix: str) -> str:
        return f"{prefix}_{self.reason}"


@dataclass(frozen=True)
class LineLimits:
    line: str
    cpu: int            # processors per command, at most this server's
    ram_mb: int         # RAM ceiling per command
    concurrency: int    # 0 = refused, 1 = one at a time

    @property
    def ram_bytes(self) -> int:
        return self.ram_mb * MIB


# ── values ──────────────────────────────────────────────────────────────────

def _values():
    from flowgate.account.settings.system import runtime_values
    return runtime_values


def default(line: str, field: str) -> int:
    return int(_values().SPECS[key(line, field)].default)


def processors() -> int:
    from flowgate.delivery.report.self_check import policy
    return len(policy.processor_ids()) or 1


def legacy_concurrency(pool: int, cpu: int) -> int:
    """The Self-check concurrency an old ``selfcheck_host_limit`` (a processor pool) stands for:
    as many runs of ``cpu`` processors as fill the pool, at least one."""
    return max(1, -(-int(pool) // max(1, int(cpu))))


def selfcheck_pool(cpu: int, concurrency: int, processor_count: int | None = None) -> int:
    """The Self-check processor pool (``policy.host_capacity`` cap): its concurrency times its CPU,
    within this server's processors."""
    count = processor_count if processor_count is not None else processors()
    return max(1, min(count, max(1, int(cpu)) * max(1, int(concurrency))))


def _legacy_selfcheck_concurrency(cpu: int) -> int | None:
    values = _values()
    pool = values.stored_int("selfcheck_host_limit")
    if pool is None:
        from flowgate.delivery.report.self_check import policy
        pool = policy._env_int(policy.HOST_LIMIT_ENV, None)
        if pool is not None and pool < 1:
            pool = None
    if pool is None:
        return None
    return min(values.SPECS[key(SELFCHECK, "concurrency")].high, legacy_concurrency(pool, cpu))


def limits(line: str) -> LineLimits:
    """The line's limits as they apply right now (saved value, else default)."""
    if line not in LINES:
        raise ValueError(f"unknown command line: {line!r}")
    values = _values()

    def read(field: str) -> int | None:
        return values.stored_int(key(line, field))

    cpu = read("cpu")
    cpu = min(processors(), cpu if cpu is not None else default(line, "cpu"))
    ram = read("ram_mb")
    ram = ram if ram is not None else default(line, "ram_mb")
    concurrency = read("concurrency")
    if concurrency is None and line == SELFCHECK:
        concurrency = _legacy_selfcheck_concurrency(cpu)
    concurrency = concurrency if concurrency is not None else default(line, "concurrency")
    return LineLimits(line, max(1, cpu), ram, max(0, concurrency))


def wait_limit_sec() -> int:
    """How long an AI or card command waits for its line or the budget (Self-check: its queue's
    ``selfcheck_queue_wait_sec``)."""
    saved = _values().stored_int(WAIT_KEY)
    return saved if saved is not None else int(_values().SPECS[WAIT_KEY].default)


def budget_auto_mb(total_bytes: int | None = None) -> int | None:
    total = total_bytes if total_bytes is not None else memory_limit.physical_memory()
    if not total:
        return None
    usable_mb = (int(total * AUTO_SHARE) - AUTO_FLOWGATE) // MIB
    return max(AUTO_MIN_MB, usable_mb // AUTO_STEP_MB * AUTO_STEP_MB)


def budget_mb() -> tuple[int | None, str]:
    """``(budget in MiB, "saved" | "auto")``; None = unknown (the server's RAM unreadable, nothing
    saved): no budget wait."""
    saved = _values().stored_int(BUDGET_KEY)
    if saved:
        return saved, "saved"
    return budget_auto_mb(), "auto"


# ── the server's shared ledger ──────────────────────────────────────────────
#
# Every command of this server -- whichever server instance started it -- has one row in
# ``command_slots`` (migration 220), keyed by the server (``instance_registry.node_key``): waiting
# while it waits, running with the RAM it took once admitted. Admission counts the server's
# running rows of the line and sums their RAM under one lock row (``command_slots_lock``), so the
# line's concurrency and the RAM budget hold across every instance of the server, and the status
# screen reads the same rows. A row is kept alive by its instance (``HEARTBEAT_SEC``); a row not
# refreshed for ``LIVE_SEC`` belongs to an instance that stopped and no longer counts.

LIVE_SEC = 60
HEARTBEAT_SEC = 15
LOCK_ID = "command_slots"
WAITING, RUNNING = "waiting", "running"


def _host() -> str:
    try:
        from flowgate.infra.git.locks import instance_registry
        return instance_registry.node_key()
    except Exception:  # noqa: BLE001
        import socket
        return socket.gethostname().lower()


def _fits(rows: list[dict], slot_id: str, line: str, counted: bool, concurrency: int,
          need: int, budget: int | None) -> bool:
    """Room for the slot among the server's running rows: the line's concurrency (when it counts)
    and the RAM budget (when one applies)."""
    running = [r for r in rows if r["state"] == RUNNING and r["slot_id"] != slot_id]
    if counted and sum(1 for r in running if r["line"] == line and int(r["counted"] or 0)) >= concurrency:
        return False
    if budget is not None and sum(int(r["ram_mb"] or 0) for r in running) + need > budget:
        return False
    return True


class _StoreLedger:
    """The ledger in the store every instance of the server shares."""

    @staticmethod
    def _store():
        from flowgate.infra.db import connection
        return connection.get_store()

    @staticmethod
    def _stamp(offset_sec: int = 0) -> str:
        from flowgate.infra.db.connection import now_iso
        return (datetime.fromisoformat(now_iso()) + timedelta(seconds=offset_sec)).isoformat(timespec="seconds")

    def _lock(self, store) -> None:
        from flowgate.infra.db import dialect
        if store.dialect == dialect.SQLITE:
            locked = store._execute_affected(
                "UPDATE command_slots_lock SET updated_at = updated_at WHERE lock_id = ?", [LOCK_ID])
        else:
            locked = store._fetch_one(
                "SELECT lock_id FROM command_slots_lock WHERE lock_id = ? FOR UPDATE", [LOCK_ID]) is not None
        if not locked:
            raise RuntimeError("command_slots_lock row is missing")

    def rows(self, host: str) -> list[dict]:
        rows = self._store()._fetch_all(
            "SELECT slot_id, cmd_line, state, counted, ram_mb, ref, created_at FROM command_slots"
            " WHERE host_node_key = ? AND alive_until >= ?", [host, self._stamp()]) or []
        return [{**row, "line": row["cmd_line"]} for row in rows]

    def add(self, slot_id: str, host: str, line: str, counted: bool, ref: str | None) -> None:
        now = self._stamp()
        self._store()._execute(
            "INSERT INTO command_slots (slot_id, host_node_key, cmd_line, state, counted, ram_mb, ref, owner_pid,"
            " created_at, alive_until) VALUES (?, ?, ?, 'waiting', ?, 0, ?, ?, ?, ?)",
            [slot_id, host, line, int(counted), ref, os.getpid(), now, self._stamp(LIVE_SEC)])

    def admit(self, slot_id: str, host: str, line: str, counted: bool, concurrency: int,
              need: int, budget: int | None, ref: str | None) -> bool:
        store = self._store()
        if not _fits(self.rows(host), slot_id, line, counted, concurrency, need, budget):
            return False                       # plainly no room: no lock taken
        with store.transaction():
            self._lock(store)
            now = self._stamp()
            store._execute("DELETE FROM command_slots WHERE host_node_key = ? AND alive_until < ?", [host, now])
            if not _fits(self.rows(host), slot_id, line, counted, concurrency, need, budget):
                return False
            until = self._stamp(LIVE_SEC)
            if not store._execute_affected(
                    "UPDATE command_slots SET state = 'running', ram_mb = ?, alive_until = ? WHERE slot_id = ?",
                    [need, until, slot_id]):
                # the waiting row lapsed (this instance stalled past LIVE_SEC): admitted all the same
                store._execute(
                    "INSERT INTO command_slots (slot_id, host_node_key, cmd_line, state, counted, ram_mb, ref,"
                    " owner_pid, created_at, alive_until) VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)",
                    [slot_id, host, line, int(counted), need, ref, os.getpid(), now, until])
        return True

    def drop_ram(self, slot_id: str) -> None:
        self._store()._execute("UPDATE command_slots SET ram_mb = 0 WHERE slot_id = ?", [slot_id])

    def remove(self, slot_id: str) -> None:
        self._store()._execute("DELETE FROM command_slots WHERE slot_id = ?", [slot_id])

    def heartbeat(self, slot_ids: list[str]) -> None:
        until = self._stamp(LIVE_SEC)
        for at in range(0, len(slot_ids), 200):
            chunk = slot_ids[at:at + 200]
            self._store()._execute(
                "UPDATE command_slots SET alive_until = ? WHERE slot_id IN (" + ", ".join("?" for _ in chunk) + ")",
                [until, *chunk])


class _MemoryLedger:
    """The same ledger kept in this process -- only under ``TESTING=1`` without the store
    (``use_store_in_tests``), where unit tests have no database."""

    def __init__(self):
        self._lock = threading.Lock()
        self._rows: dict[str, dict] = {}

    def rows(self, host: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._rows.values() if r["host"] == host]

    def add(self, slot_id, host, line, counted, ref) -> None:
        with self._lock:
            self._rows[slot_id] = {"slot_id": slot_id, "host": host, "line": line, "state": WAITING,
                                   "counted": int(counted), "ram_mb": 0, "ref": ref,
                                   "created_at": datetime.now().astimezone().isoformat(timespec="seconds")}

    def admit(self, slot_id, host, line, counted, concurrency, need, budget, ref) -> bool:
        with self._lock:
            rows = [r for r in self._rows.values() if r["host"] == host]
            if not _fits(rows, slot_id, line, counted, concurrency, need, budget):
                return False
            row = self._rows.setdefault(slot_id, {"slot_id": slot_id, "host": host, "line": line,
                                                  "counted": int(counted), "ref": ref,
                                                  "created_at": datetime.now().astimezone().isoformat(timespec="seconds")})
            row.update(state=RUNNING, ram_mb=need)
            return True

    def drop_ram(self, slot_id) -> None:
        with self._lock:
            if slot_id in self._rows:
                self._rows[slot_id]["ram_mb"] = 0

    def remove(self, slot_id) -> None:
        with self._lock:
            self._rows.pop(slot_id, None)

    def heartbeat(self, slot_ids) -> None:
        pass


_store_ledger = _StoreLedger()
_memory_ledger = _MemoryLedger()
_tests_use_store = False


def use_store_in_tests(enabled: bool) -> None:
    """Tests with a real store use the shared ledger as the server does."""
    global _tests_use_store
    _tests_use_store = enabled


def _ledger():
    if os.environ.get("TESTING") == "1" and not _tests_use_store:
        return _memory_ledger
    return _store_ledger


# ── admission ───────────────────────────────────────────────────────────────

_cond = threading.Condition()       # wakes this instance's waiters at once when one of its slots ends
_tracked: set[str] = set()          # this instance's rows, kept alive by the heartbeat
_heartbeat: list[threading.Thread] = []
_bound = threading.local()


def _heartbeat_loop() -> None:
    while True:
        time.sleep(HEARTBEAT_SEC)
        with _cond:
            ids = sorted(_tracked)
        if ids:
            try:
                _ledger().heartbeat(ids)
            except Exception:  # noqa: BLE001 -- retried on the next beat
                _log.warning("command slot heartbeat failed", exc_info=True)


def _track(slot_id: str) -> None:
    with _cond:
        _tracked.add(slot_id)
        if not _heartbeat:
            thread = threading.Thread(target=_heartbeat_loop, name="command-slot-heartbeat", daemon=True)
            _heartbeat.append(thread)
            thread.start()


def _untrack(slot_id: str) -> None:
    with _cond:
        _tracked.discard(slot_id)
        _cond.notify_all()


def _forget(ledger, slot_id: str) -> None:
    try:
        ledger.remove(slot_id)
    except Exception:  # noqa: BLE001 -- the row lapses after LIVE_SEC without its heartbeat
        _log.warning("removing a command slot failed", exc_info=True)
    _untrack(slot_id)


class Slot:
    """One admitted command: its line's limits, the RAM it took from the budget, its cgroup
    (Linux) and what was measured of it."""

    def __init__(self, limits_: LineLimits, ram_mb: int, ram_enforced: bool, counted: bool,
                 slot_id: str | None = None, ledger=None):
        self.line = limits_.line
        self.limits = limits_
        self.cpu = limits_.cpu
        self.ram_mb = ram_mb
        self.ram_enforced = ram_enforced
        self.counted = counted
        self.slot_id = slot_id
        self._ledger = ledger
        self.cgroup: memory_limit.Cgroup | None = None
        self.peak_bytes = 0
        self.memory_exceeded = False
        self._monitor_stop: threading.Event | None = None
        self._monitor: threading.Thread | None = None
        self._released = False

    # what executor.spawn asks
    def memory_limit_bytes(self) -> int | None:
        return self.limits.ram_bytes if self.ram_enforced else None

    def cgroup_path(self) -> str | None:
        """POSIX: the command's cgroup folder, made on the first ask. None = no RAM ceiling for
        this command (none can be set here; its RAM goes back to the budget)."""
        if not self.ram_enforced or os.name == "nt":
            return None
        if self.cgroup is None:
            try:
                self.cgroup = memory_limit.Cgroup.create(self.limits.ram_bytes)
            except memory_limit.Unavailable:
                self.drop_ram()
                return None
        return str(self.cgroup.path)

    def drop_ram(self, reason: str | None = None) -> None:
        """No RAM ceiling could be put on this command after all: it runs with its CPU and
        concurrency limits only and its RAM goes back to the budget. ``reason`` marks the RAM
        ceiling unavailable (the status screen shows it) until the next retry."""
        if reason:
            memory_limit.mark_unavailable(reason)
        self.ram_enforced = False
        self.ram_mb = 0
        if self._ledger is not None and self.slot_id is not None:
            try:
                self._ledger.drop_ram(self.slot_id)
            except Exception:  # noqa: BLE001
                _log.warning("giving back a command's RAM failed", exc_info=True)
        with _cond:
            _cond.notify_all()

    @contextlib.contextmanager
    def bind(self):
        """``executor.spawn`` calls made inside take this slot's limits (callers keep their
        five-argument spawn call)."""
        previous = getattr(_bound, "slot", None)
        _bound.slot = self
        try:
            yield self
        finally:
            _bound.slot = previous

    # measuring
    def note_peak(self, value: int | None) -> None:
        if value and value > self.peak_bytes:
            self.peak_bytes = int(value)

    def sample(self, owner=None) -> None:
        peak = None
        if owner is not None and hasattr(owner, "memory_peak"):
            peak = owner.memory_peak()
        elif self.cgroup is not None:
            peak = self.cgroup.peak()
        self.note_peak(peak)

    @staticmethod
    def _watches(owner) -> bool:
        """Windows: the Job carries the RAM ceiling and reports a breach on its completion port."""
        return owner is not None and bool(getattr(owner, "memory_limit_applied", False))

    def _breached(self, control, owner) -> None:
        if not self.memory_exceeded:
            self.memory_exceeded = True
            control.cancel()               # the Job: the whole tree of this command, nothing else

    def start_monitor(self, control) -> None:
        """While the command runs: sample its peak every second, and on Windows wait for the
        Job's JOB_OBJECT_MSG_JOB_MEMORY_LIMIT -- posted when a member asks for memory over the
        ceiling (the allocation fails, the process keeps running) -- and end the Job for it.
        Linux needs no watch: the kernel ends the cgroup's tree (``memory.oom.group``)."""
        if self._monitor_stop is not None:
            return
        owner = getattr(control, "owner", None)
        if owner is None and self.cgroup is None:
            return
        stop = threading.Event()
        self._monitor_stop = stop
        watch = self._watches(owner)

        def loop() -> None:
            next_sample = time.monotonic() + MONITOR_SEC
            while not stop.is_set():
                try:
                    if watch:
                        if owner.memory_limit_hit(timeout_ms=int(POLL_SEC * 1000)):
                            self._breached(control, owner)
                    else:
                        stop.wait(POLL_SEC)
                    if time.monotonic() >= next_sample:
                        next_sample = time.monotonic() + MONITOR_SEC
                        self.sample(owner)
                except Exception:  # noqa: BLE001 -- telemetry never changes the run
                    _log.debug("command memory watch failed", exc_info=True)
                    stop.wait(POLL_SEC)

        self._monitor = threading.Thread(target=loop, name=f"command-memory-{self.line}", daemon=True)
        self._monitor.start()

    def collect(self, control=None) -> bool:
        """After the process ended: stop the watch, take the last peak and judge. True = the
        command went over its RAM ceiling: the cgroup's OOM kill (Linux), or the Job's
        memory-limit message (Windows) -- also one posted before the watch ever looked, for a
        command that ended at once."""
        if self._monitor_stop is not None:
            self._monitor_stop.set()
        if self._monitor is not None:
            self._monitor.join(timeout=POLL_SEC * 4)
        owner = getattr(control, "owner", None)
        try:
            self.sample(owner)
        except Exception:  # noqa: BLE001
            pass
        if self._watches(owner) and owner.memory_limit_hit(timeout_ms=0):
            self.memory_exceeded = True
        if self.cgroup is not None and self.cgroup.oom_killed():
            self.memory_exceeded = True
        return self.memory_exceeded

    def release(self) -> None:
        """Give the slot and its RAM back. Safe to call more than once."""
        if self._released:
            return
        self._released = True
        if self._monitor_stop is not None:
            self._monitor_stop.set()
        if self.cgroup is not None:
            try:
                self.cgroup.remove()
            except Exception:  # noqa: BLE001
                _log.warning("command cgroup removal failed", exc_info=True)
        self.ram_mb = 0
        if self._ledger is not None and self.slot_id is not None:
            _forget(self._ledger, self.slot_id)
        if self.peak_bytes:
            try:
                record_peak(self.line, self.peak_bytes)
            except Exception:  # noqa: BLE001
                _log.warning("recording the command memory peak failed", exc_info=True)


def bound_slot() -> Slot | None:
    return getattr(_bound, "slot", None)


def line_full(line: str) -> bool:
    """Whether the line's running commands on this server already fill its concurrency (the RAM
    budget not looked at). The queue passes such a line over; a line with room whose oldest
    request still does not fit waits for RAM."""
    try:
        rows = _ledger().rows(_host())
    except Exception:  # noqa: BLE001 -- unknown: let admission decide
        return False
    running = sum(1 for r in rows if r["line"] == line and r["state"] == RUNNING and int(r.get("counted") or 0))
    return running >= limits(line).concurrency


def acquire(line: str, *, wait_sec: float | None = None,
            cancelled: Optional[Callable[[], object]] = None, count_concurrency: bool = True,
            ref: str | None = None) -> Slot:
    """Wait until the line has room on this server and the server's budget has the line's RAM,
    then take both (``command_slots``: shared by every instance of the server).

    ``cancelled()`` is asked while waiting; a truthy answer ends the wait with
    ``LimitRefused(CANCELLED, str(answer))``. ``count_concurrency=False``: the caller enforces the
    line's concurrency itself (the Self-check queue); only the budget is waited for. ``ref``: what
    the slot is for (the Self-check run id), so the status tells a run waiting for RAM from a
    running one. Raises ``LimitRefused`` (DISABLED at once for concurrency 0, OVER_BUDGET at once
    when the line's RAM is more than the whole budget, WAIT_EXPIRED past ``wait_sec``)."""
    deadline = time.monotonic() + (wait_limit_sec() if wait_sec is None else max(0.0, float(wait_sec)))
    ram_enforced = bool(memory_limit.status()["enforced"])
    ledger, host = _ledger(), _host()
    slot_id = "cs_" + uuid.uuid4().hex
    try:
        ledger.add(slot_id, host, line, count_concurrency, ref)
    except Exception:  # noqa: BLE001 -- admission writes the row itself (admit)
        _log.warning("registering a waiting command failed", exc_info=True)
    _track(slot_id)
    try:
        while True:
            current = limits(line)          # re-read: a saved value applies to a waiting command too
            if count_concurrency and current.concurrency == 0:
                raise LimitRefused(DISABLED)
            budget = budget_mb()[0] if ram_enforced else None
            need = current.ram_mb if budget is not None else 0   # no budget known: nothing to take
            if budget is not None and need > budget:
                raise LimitRefused(OVER_BUDGET)
            try:
                admitted = ledger.admit(slot_id, host, line, count_concurrency, current.concurrency,
                                        need, budget, ref)
            except Exception:  # noqa: BLE001 -- a store error waits like a full line
                _log.warning("command admission failed; waiting", exc_info=True)
                admitted = False
            if admitted:
                return Slot(current, need, ram_enforced, count_concurrency, slot_id, ledger)
            reason = cancelled() if cancelled is not None else None
            if reason:
                raise LimitRefused(CANCELLED, str(reason))
            left = deadline - time.monotonic()
            if left <= 0:
                raise LimitRefused(WAIT_EXPIRED)
            with _cond:
                _cond.wait(min(POLL_SEC, left))
    except BaseException:
        _forget(ledger, slot_id)
        raise


# ── 7-day memory peak per line ──────────────────────────────────────────────

_peak_lock = threading.Lock()
_peaks: dict[str, dict[str, int]] = {}


def _store_readable() -> bool:
    return os.environ.get("TESTING") != "1" or bool(getattr(_values(), "_tests_read_store", False))


def _cutoff(today: date | None = None) -> str:
    return ((today or date.today()) - timedelta(days=PEAK_DAYS - 1)).isoformat()


def _load_peaks(line: str) -> dict[str, int]:
    days = dict(_peaks.get(line, {}))
    if _store_readable():
        try:
            from flowgate.account.settings.repository import system_settings
            raw = system_settings.get_value(PEAK_KEY.format(line=line))
            for day, value in (json.loads(raw) if raw else {}).items():
                if isinstance(value, int) and value > days.get(day, 0):
                    days[day] = value
        except Exception:  # noqa: BLE001 -- a status read never fails on the record
            pass
    return days


def record_peak(line: str, value: int, today: date | None = None) -> None:
    """Keep the day's highest peak of the line (last ``PEAK_DAYS`` days)."""
    day = (today or date.today()).isoformat()
    with _peak_lock:
        days = _load_peaks(line)
        if days.get(day, 0) >= value:
            return
        days[day] = int(value)
        cutoff = _cutoff(today)
        days = {d: v for d, v in days.items() if d >= cutoff}
        _peaks[line] = days
        if _store_readable():
            from flowgate.account.settings.repository import system_settings
            system_settings.set_value(PEAK_KEY.format(line=line), json.dumps(days, sort_keys=True), "string")


def peak_7d(line: str, today: date | None = None) -> int | None:
    cutoff = _cutoff(today)
    values = [v for d, v in _load_peaks(line).items() if d >= cutoff]
    return max(values) if values else None


# ── status ──────────────────────────────────────────────────────────────────

def _selfcheck_counts(waiting_refs: list[str]) -> tuple[int, int] | None:
    """``(running, queued)`` Self-check runs from the store, or None. Running: this host's
    active runs except those still waiting for RAM (``waiting_refs``) -- no process of theirs
    has started."""
    try:
        from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
        node = _host()
        return db_runs.host_active_runs(node, exclude=waiting_refs), db_runs.count_queued()
    except Exception:  # noqa: BLE001
        return None


QUEUE_REF_PREFIX = "cr_"     # command_queue request ids (F127-5)
LIST_LIMIT = 50              # status lists: per line and state, oldest first


def _queued_counts() -> dict[str, int]:
    if _ledger() is not _store_ledger:     # unit tests without the store
        return {}
    from flowgate.infra.process import command_queue
    return command_queue.queued_counts()


def _ordered(items: list[dict]) -> list[dict]:
    """Oldest first by ``enqueued_at`` (stable: equal stamps keep their order), at most ``LIST_LIMIT``."""
    return sorted(items, key=lambda i: (i.get("enqueued_at") is None, i.get("enqueued_at") or ""))[:LIST_LIMIT]


def _queue_lists(selfcheck_waiting: set[str], direct: dict[str, dict[str, list]]) -> dict[str, dict]:
    """Per line the waiting and running requests (F127-5): the queues' rows, plus commands of
    callers that still take a slot directly (``acquire``; no command summary, ``enqueued_at`` = when
    the slot was asked for). Ordered and capped again after the merge."""
    lists: dict[str, dict] = {line: {"waiting": [], "running": []} for line in LINES}
    if _ledger() is _store_ledger:
        try:
            from flowgate.infra.process import command_queue
            lists = command_queue.lists(selfcheck_waiting, LIST_LIMIT)
        except Exception:  # noqa: BLE001 -- a status read never fails on a list
            _log.warning("reading the command queue lists failed", exc_info=True)
    for line, states in direct.items():
        for state, rows in states.items():
            lists.setdefault(line, {"waiting": [], "running": []})[state].extend(
                {"request_id": row["slot_id"], "line": line, "summary": None,
                 "status": "running" if state == "running" else "queued",
                 "enqueued_at": row.get("created_at"), "started_at": None} for row in rows)
    return {line: {state: _ordered(items) for state, items in states.items()} for line, states in lists.items()}


def status() -> dict:
    """What the 명령 실행 screen draws live: whether RAM ceilings apply, the server's budget and
    every line's running / waiting counts and 7-day memory peak -- every instance of the server
    counted (``command_slots``). A command counts once: waiting until it is admitted, running
    after."""
    ram = memory_limit.status()
    budget, source = budget_mb()
    physical = memory_limit.physical_memory()
    try:
        rows = _ledger().rows(_host())
    except Exception:  # noqa: BLE001 -- a status read never fails on the ledger
        _log.warning("reading the command slots failed", exc_info=True)
        rows = []
    running = {line: 0 for line in LINES}
    waiting = {line: 0 for line in LINES}
    reserved = 0
    selfcheck_waiting: list[str] = []
    direct: dict[str, dict[str, list]] = {line: {"waiting": [], "running": []} for line in LINES}
    for row in rows:
        if row["line"] not in running:
            continue
        queued = str(row.get("ref") or "").startswith(QUEUE_REF_PREFIX)
        if row["state"] == RUNNING:
            running[row["line"]] += 1
            reserved += int(row["ram_mb"] or 0)
            if not queued and row["line"] != SELFCHECK:
                direct[row["line"]]["running"].append(row)
        elif not queued:                    # a queue request's admission try is counted as queued
            waiting[row["line"]] += 1
            if row["line"] == SELFCHECK and row.get("ref"):
                selfcheck_waiting.append(row["ref"])
            elif row["line"] != SELFCHECK:
                direct[row["line"]]["waiting"].append(row)
    queue = _queue_lists(set(selfcheck_waiting), direct)
    queued_counts = _queued_counts()
    lines, total = [], 0
    for line in LINES:
        current = limits(line)
        line_running, line_waiting = running[line], waiting[line] + queued_counts.get(line, 0)
        if line == SELFCHECK:
            counts = _selfcheck_counts(selfcheck_waiting)
            if counts is not None:
                # the queue's waiting requests plus the claimed runs waiting for RAM
                line_running, line_waiting = counts[0], counts[1] + waiting[line]
        peak = peak_7d(line)
        total += current.ram_mb * current.concurrency
        lines.append({
            "line": line, "cpu": current.cpu, "ram_mb": current.ram_mb, "concurrency": current.concurrency,
            "running": line_running, "waiting": line_waiting,
            "peak_7d_mb": None if peak is None else round(peak / MIB, 1),
            "queue": queue.get(line, {"waiting": [], "running": []}),
        })
    return {
        "ram_limit": ram,
        "budget": {
            "value_mb": budget, "source": source, "auto_mb": budget_auto_mb(physical),
            "reserved_mb": reserved, "limit_total_mb": total, "applied": bool(ram["enforced"]),
            "physical_mb": None if not physical else physical // MIB,
        },
        "lines": lines,
        "processors": processors(),
    }
