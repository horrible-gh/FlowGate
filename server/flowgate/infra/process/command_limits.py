"""Command execution limits.

Every command FlowGate starts belongs to one line, named by where it was started -- never by the
program or its language:

- ``selfcheck``: TR Self-check runs (``delivery.report.self_check``) and TR approval validation
- ``ai``: commands an AI asks for while it works (run_command / chat-commands)
- ``card``: card command lists (``card_commands``)
- ``test``: test cards

Each line has a CPU count, a RAM ceiling and a concurrency per command (0 = refused, 1 = one at a
time). The ceilings cover the command and every process under it (``executor.spawn``: the
processor set / Job affinity for CPU, ``memory_limit`` for RAM). The server has one command RAM
budget.

This module holds the values, the per-command ``Slot`` and the 7-day peaks. Admission belongs to
the queue's controller (``command_queue``), which counts the queue rows themselves.
Values are read on every admission (``runtime_values``), so a saved value applies without a
restart. Where no RAM ceiling can be set (``memory_limit.status()``), CPU and concurrency still
apply and the budget is not used.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Optional

from flowgate.infra.process import memory_limit
from flowgate.shared import locale as request_locale

_log = logging.getLogger(__name__)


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

# Refusal reasons (``command_queue`` error codes are ``command_<reason>``).
DISABLED = "disabled"
WAIT_EXPIRED = "wait_expired"
OVER_BUDGET = "ram_over_budget"
CANCELLED = "cancelled"
MEMORY_EXCEEDED = "memory_exceeded"
MEMORY_EXCEEDED_TEXTS = {"ko": "메모리 초과로 중단", "en": "Stopped: memory limit exceeded", "ja": "メモリ超過のため中断"}
REFUSAL_TEXTS = {
    DISABLED: {"ko": "명령 실행 금지 (동시 실행 0)", "en": "Command execution is disabled (concurrency 0)",
               "ja": "コマンドの実行は禁止されています（同時実行 0）"},
    WAIT_EXPIRED: {"ko": "명령 실행 대기 시간 초과", "en": "Timed out waiting to run the command",
                   "ja": "コマンド実行の待機時間を超過しました"},
    OVER_BUDGET: {"ko": "RAM 상한이 명령 RAM 예산보다 큼",
                  "en": "The RAM limit is larger than the command RAM budget",
                  "ja": "RAM上限がコマンドのRAM予算を超えています"},
    CANCELLED: {"ko": "대기 중 취소", "en": "Cancelled while waiting", "ja": "待機中にキャンセルされました"},
}
MEMORY_EXCEEDED_TEXT = MEMORY_EXCEEDED_TEXTS["ko"]
REFUSAL_TEXT = {reason: texts["ko"] for reason, texts in REFUSAL_TEXTS.items()}


def refusal_text(reason: str, locale: Optional[str] = None) -> str:
    """Why a command did not start, in ``locale`` (ko without one); an unknown reason is itself."""
    texts = REFUSAL_TEXTS.get(reason)
    return texts[request_locale.normalize(locale)] if texts else reason


def memory_note(slot: "Slot | None", locale: Optional[str] = None) -> str:
    """The line a result carries when its command went over its RAM ceiling."""
    text = MEMORY_EXCEEDED_TEXTS[request_locale.normalize(locale)]
    return text if slot is None else f"{text} (RAM {slot.limits.ram_mb} MB)"


def key(line: str, field: str) -> str:
    return f"command_{line}_{field}"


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
    """How long a queued command waits for its line or the budget (Self-check: its queue's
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


# ── one admitted command ────────────────────────────────────────────────────

class Slot:
    """One command the queue admitted (``command_queue``): its line's limits, the RAM it took from
    the budget, its cgroup (Linux) and what was measured of it. ``on_drop`` gives the RAM back on
    the queue row, ``on_release`` runs once when the command ended."""

    def __init__(self, limits_: LineLimits, ram_mb: int, ram_enforced: bool,
                 on_drop: Optional[Callable[[], None]] = None,
                 on_release: Optional[Callable[[], None]] = None):
        self.line = limits_.line
        self.limits = limits_
        self.cpu = limits_.cpu
        self.ram_mb = ram_mb
        self.ram_enforced = ram_enforced
        self._on_drop = on_drop
        self._on_release = on_release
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
        if self._on_drop is not None:
            try:
                self._on_drop()
            except Exception:  # noqa: BLE001
                _log.warning("giving back a command's RAM failed", exc_info=True)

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
        if self._on_release is not None:
            try:
                self._on_release()
            except Exception:  # noqa: BLE001
                _log.warning("giving back a command slot failed", exc_info=True)
        if self.peak_bytes:
            try:
                record_peak(self.line, self.peak_bytes)
            except Exception:  # noqa: BLE001
                _log.warning("recording the command memory peak failed", exc_info=True)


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

LIST_LIMIT = 50              # status lists: per line and state, oldest first


def _empty_usage() -> dict:
    return {"running": {line: 0 for line in LINES}, "waiting": {line: 0 for line in LINES},
            "reserved_mb": 0, "lists": {line: {"waiting": [], "running": []} for line in LINES}}


def status() -> dict:
    """Live command execution screen state: whether RAM ceilings apply, the server's budget and
    every line's running / waiting counts, queue lists and 7-day memory peak -- read from the
    queue rows (``command_queue.usage``), so every instance of the server is counted."""
    ram = memory_limit.status()
    budget, source = budget_mb()
    physical = memory_limit.physical_memory()
    try:
        from flowgate.infra.process import command_queue
        usage = command_queue.usage(LIST_LIMIT)
    except Exception:  # noqa: BLE001 -- a status read never fails on the queue
        _log.warning("reading the command queue failed", exc_info=True)
        usage = _empty_usage()
    lines, total = [], 0
    for line in LINES:
        current = limits(line)
        peak = peak_7d(line)
        total += current.ram_mb * current.concurrency
        lines.append({
            "line": line, "cpu": current.cpu, "ram_mb": current.ram_mb, "concurrency": current.concurrency,
            "running": usage["running"].get(line, 0), "waiting": usage["waiting"].get(line, 0),
            "peak_7d_mb": None if peak is None else round(peak / MIB, 1),
            "queue": usage["lists"].get(line, {"waiting": [], "running": []}),
        })
    return {
        "ram_limit": ram,
        "budget": {
            "value_mb": budget, "source": source, "auto_mb": budget_auto_mb(physical),
            "reserved_mb": usage["reserved_mb"], "limit_total_mb": total, "applied": bool(ram["enforced"]),
            "physical_mb": None if not physical else physical // MIB,
        },
        "lines": lines,
        "processors": processors(),
    }
