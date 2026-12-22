"""The command run queue and its controller.

A place that runs a command registers it (``enqueue``) and, when it needs the result, waits for
it (``wait``); no place starts a command process itself (enforced by ``test_command_spawn_guard``).
The controller -- one per server instance, all reading one table (``command_runs``) -- compares
the lines' oldest requests and starts the oldest one only when its line's concurrency and the
server's command RAM budget have room. Room is counted from the queue rows themselves (running
``command_runs`` rows and admitted ``tr_self_check_runs`` rows of this host, ``ram_mb`` /
``command_ram_mb``) under one lock row (``command_queue_lock``), so it holds across instances.
A request that does not fit stays queued. After every start the heads are compared again; a full
line is passed over, but when the oldest head waits for RAM no younger request takes it.

- Lines: ``ai``, ``card``, ``test`` and ``selfcheck`` (TR approval validation). Self-check runs stay
  on their own queue rows (``tr_self_check_runs``: order, CPU reservation ``decide_reservation``,
  serial reserve, recovery); their room on the ``selfcheck`` line and their RAM are admitted here
  (``selfcheck_slot``, the same lock and counts as the queue rows) and the controller starts them
  (``spawn_selfcheck``); ``usage`` lists both.
- A request runs on the host it was registered on (its cwd is local there).
- Restart: queued rows stay. A running row whose claim lapsed is recovered by the Self-check
  release rule (``self_check.proof``): only when its owning server is proved dead (or is this
  server and the run's worker thread is gone) the row is fenced (``command_runs.fence``); a run
  whose spawn was never stamped goes back to the queue; a stamped one is ended only after its
  whole tree is proved empty (verified kill first) -- ``cancelled`` when a cancel was asked, else
  ``failed(command_interrupted)``; it is never run again. Not proved -> held, proved again next pass.
- Wait limit: a request queued longer than ``command_limits.wait_limit_sec()`` fails.
- env: ``env_ref`` names a builder registered with ``register_env`` (``name`` or ``name:arg``);
  no env values are stored. ``None`` / ``inherit`` = the server's environment. The callers'
  builders live in ``command_requests`` (loaded on first use, so every instance has them).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from flowgate.infra.process import command_limits, memory_limit
from flowgate.infra.process import command_runs as db

_log = logging.getLogger(__name__)

QUEUE_LINES = (command_limits.AI, command_limits.CARD, command_limits.TEST, command_limits.SELFCHECK)
LOCK_ID = "command_queue"
LEASE_SEC = 60
POLL_SEC = 1.0
MAINTAIN_SEC = 15.0
WAIT_POLL_SEC = 0.5

# error codes
DISABLED = "command_disabled"
OVER_BUDGET = "command_ram_over_budget"
WAIT_EXPIRED = "command_wait_expired"
CANCELLED = "command_cancelled"
TIMED_OUT = "command_timed_out"
MEMORY_EXCEEDED = "command_memory_exceeded"
SPAWN_FAILED = "command_spawn_failed"
ENV_UNKNOWN = "command_env_unknown"
INTERRUPTED = "command_interrupted"


class QueueError(ValueError):
    pass


# ── env references ──────────────────────────────────────────────────────────

_env_builders: dict[str, Callable[[str | None], dict[str, str]]] = {
    "inherit": lambda _arg: dict(os.environ),
}


def register_env(name: str, builder: Callable[[str | None], dict[str, str]]) -> None:
    """``builder(arg)`` returns the env of a request whose ``env_ref`` is ``name`` or ``name:arg``."""
    _env_builders[name] = builder


def _resolve_env(env_ref: str | None) -> dict[str, str]:
    name, _, arg = (env_ref or "inherit").partition(":")
    builder = _env_builders.get(name)
    if builder is None:
        from flowgate.infra.process import command_requests  # noqa: F401 -- registers the callers' builders
        builder = _env_builders.get(name)
    if builder is None:
        raise QueueError(ENV_UNKNOWN)
    return {str(k): str(v) for k, v in builder(arg or None).items()}


# ── public functions ────────────────────────────────────────────────────────

def _host() -> str:
    try:
        from flowgate.infra.git.locks import instance_registry
        return instance_registry.node_key()
    except Exception:  # noqa: BLE001
        import socket
        return socket.gethostname().lower()


def enqueue(line: str, argv: list[str], cwd: str | Path, *, env_ref: str | None = None,
            timeout_seconds: int = 0, source_ref: str | None = None,
            requested_by: str | None = None) -> dict:
    """Register one command; returns the stored row (``run_id``). A refused line (concurrency 0)
    is recorded failed at once (``command_disabled``)."""
    if line not in QUEUE_LINES:
        raise QueueError(f"not a queue line: {line!r}")
    if isinstance(argv, str) or not argv or not all(isinstance(part, str) for part in argv):
        raise QueueError("argv must be a non-empty list of strings")
    run_id = "cr_" + uuid.uuid4().hex[:24]
    refused = command_limits.limits(line).concurrency == 0
    row = db.create(run_id, line, _host(), list(argv), str(cwd), env_ref=env_ref,
                    timeout_seconds=max(0, int(timeout_seconds or 0)), source_ref=source_ref,
                    requested_by=requested_by, status=db.FAILED if refused else db.QUEUED,
                    error_code=DISABLED if refused else None)
    if not refused:
        wake()
    return row


def cancel(run_id: str) -> dict | None:
    """Cancel a waiting request at once, or ask whoever drives a running one (its worker, or
    recovery) to end it cancelled. Tried again when the row moved between the two states
    meanwhile, so a cancel is never lost on a run that recovery puts back in the queue."""
    for _ in range(5):
        ended = db.end_queued(run_id, db.CANCELLED, CANCELLED, cancel=True)
        if ended is not None:
            _ended(ended)
            return ended
        if db.request_cancel(run_id):
            with _local_lock:
                event = _local_cancel.get(run_id)
            if event is not None:
                event.set()
            return db.get(run_id)
        row = db.get(run_id)
        if row is None or row["status"] in db.TERMINAL:
            return row
    return db.get(run_id)


def wait(run_id: str, *, timeout_sec: float | None = None,
         cancelled: Optional[Callable[[], object]] = None) -> dict | None:
    """Wait until the request ended; returns its row. ``cancelled()`` truthy cancels it (and
    keeps waiting for the end). ``timeout_sec``: return the current row after that long."""
    deadline = None if timeout_sec is None else time.monotonic() + max(0.0, timeout_sec)
    asked = False
    while True:
        row = db.get(run_id)
        if row is None or row["status"] in db.TERMINAL:
            return row
        if not asked and cancelled is not None and cancelled():
            asked = True
            cancel(run_id)
            continue
        if deadline is not None and time.monotonic() >= deadline:
            return row
        with _done:
            _done.wait(WAIT_POLL_SEC)


def run(line: str, argv: list[str], cwd: str | Path, **kwargs) -> dict | None:
    """``enqueue`` then ``wait`` (callers that need the result at once)."""
    cancelled = kwargs.pop("cancelled", None)
    timeout_sec = kwargs.pop("wait_timeout_sec", None)
    row = enqueue(line, argv, cwd, **kwargs)
    if row["status"] in db.TERMINAL:
        return row
    return wait(row["run_id"], timeout_sec=timeout_sec, cancelled=cancelled)


# ── controller ──────────────────────────────────────────────────────────────

_wake = threading.Event()
_stop = threading.Event()
_done = threading.Condition()
_thread: list[threading.Thread] = []
_thread_lock = threading.Lock()
_local_lock = threading.Lock()
_local_cancel: dict[str, threading.Event] = {}
_local_runs: set[str] = set()        # runs whose worker thread lives in this process
_last_maintain = [0.0]

# admission outcomes (``_admit``)
ADMITTED, LINE_FULL, NO_RAM, SKIPPED = "admitted", "line_full", "no_ram", "skipped"
_DISPATCH_MAX = 256                  # starts and skips per pass at most


def wake() -> None:
    _wake.set()


def _instance() -> str:
    try:
        from flowgate.infra.git.locks import instance_registry
        instance_id = instance_registry.current_instance_id()
    except Exception:  # noqa: BLE001
        instance_id = None
    return instance_id or f"proc:{os.getpid()}"


def start() -> bool:
    """Start this instance's controller thread (idempotent)."""
    with _thread_lock:
        if _thread and _thread[0].is_alive():
            return False
        _stop.clear()
        thread = threading.Thread(target=_loop, name="command-queue-controller", daemon=True)
        _thread[:] = [thread]
        thread.start()
        return True


def shutdown(timeout: float = 5.0) -> None:
    _stop.set()
    _wake.set()
    with _thread_lock:
        threads = list(_thread)
        _thread.clear()
    for thread in threads:
        thread.join(timeout=timeout)


def _loop() -> None:
    while not _stop.is_set():
        started = 0
        try:
            if time.monotonic() - _last_maintain[0] >= MAINTAIN_SEC:
                _last_maintain[0] = time.monotonic()
                maintain()
            started = dispatch_once()
        except Exception:  # noqa: BLE001
            _log.warning("command queue controller step failed", exc_info=True)
        if not started:
            _wake.wait(POLL_SEC)
            _wake.clear()


def dispatch_once() -> int:
    """One pass: start the oldest request of all lines while it fits, comparing the lines' heads
    again after every start (or skip). A line whose concurrency is full is passed over -- that room
    is its own. When the oldest head waits for the RAM budget the pass stops, so no younger
    request of another line takes the budget first. Returns the number started."""
    host = _host()
    started, full = 0, set()
    for _ in range(_DISPATCH_MAX):
        heads = [row for row in (db.next_queued(line, host) for line in QUEUE_LINES if line not in full) if row]
        if not heads:
            break
        head = min(heads, key=lambda r: (r["queue_order"], r["run_id"]))
        outcome = _admit(head)
        if outcome == ADMITTED:
            started += 1
        elif outcome == LINE_FULL:
            full.add(head["cmd_line"])
        elif outcome == NO_RAM:
            break
        # SKIPPED: the head ended here (refused) or was cancelled / taken meanwhile
    return started


# ── admission (counted from the queue rows, under ``command_queue_lock``) ──

def _store():
    from flowgate.infra.db.connection import get_store
    return get_store()


def _lock(store) -> None:
    """First statement of an admission transaction: one admission at a time across instances
    (SQLite: a no-op UPDATE takes the write lock; PostgreSQL / MySQL: SELECT ... FOR UPDATE)."""
    from flowgate.infra.db import dialect
    if store.dialect == dialect.SQLITE:
        locked = store._execute_affected(
            "UPDATE command_queue_lock SET updated_at = updated_at WHERE lock_id = ?", [LOCK_ID])
    else:
        locked = store._fetch_one(
            "SELECT lock_id FROM command_queue_lock WHERE lock_id = ? FOR UPDATE", [LOCK_ID]) is not None
    if not locked:
        raise RuntimeError("command_queue_lock row is missing")


_SC_ACTIVE = "status IN ('pending', 'running') AND (host_node_key = ? OR host_node_key IS NULL)"


def _selfcheck_reserved_mb(host: str) -> int:
    row = _store()._fetch_one(
        f"SELECT COALESCE(SUM(command_ram_mb), 0) AS n FROM tr_self_check_runs WHERE {_SC_ACTIVE}", [host]) or {}
    return int(row.get("n") or 0)


def _selfcheck_admitted(host: str, exclude: str | None = None) -> int:
    """Active Self-check runs of this host admitted by ``selfcheck_slot`` (``command_ram_mb`` set)."""
    row = _store()._fetch_one(
        f"SELECT COUNT(*) AS n FROM tr_self_check_runs WHERE {_SC_ACTIVE} AND command_ram_mb IS NOT NULL"
        " AND self_check_run_id <> ?", [host, exclude or ""]) or {}
    return int(row.get("n") or 0)


def _reserved_mb(host: str) -> int:
    """RAM taken from the budget on this host: running queue rows and admitted Self-check runs."""
    return db.reserved_mb(host) + _selfcheck_reserved_mb(host)


def _line_running(line: str, host: str, exclude: str | None = None) -> int:
    """Running requests of the line on this host. ``selfcheck``: TR approval commands plus the
    admitted Self-check runs, so both count against one concurrency."""
    count = db.running_count(host, line)
    if line == command_limits.SELFCHECK:
        count += _selfcheck_admitted(host, exclude)
    return count


def _budget() -> tuple[bool, int | None]:
    """``(RAM ceilings apply, budget MiB or None = no budget wait)``."""
    enforced = bool(memory_limit.status()["enforced"])
    return enforced, (command_limits.budget_mb()[0] if enforced else None)


def _admit(row: dict) -> str:
    """Take the line's room and the RAM for ``row`` and claim it (``ADMITTED``). ``LINE_FULL`` /
    ``NO_RAM``: no room, it stays queued. ``SKIPPED``: it ended here (refused) or is no longer
    queued."""
    line, rid = row["cmd_line"], row["run_id"]
    current = command_limits.limits(line)
    if current.concurrency == 0:
        _ended(db.end_queued(rid, db.FAILED, DISABLED))
        return SKIPPED
    enforced, budget = _budget()
    need = current.ram_mb if budget is not None else 0
    if budget is not None and need > budget:
        _ended(db.end_queued(rid, db.FAILED, OVER_BUDGET))
        return SKIPPED
    host = _host()

    def full() -> bool:
        return _line_running(line, host) >= current.concurrency

    if full():
        return LINE_FULL                     # plainly full: no lock taken
    owner = f"{_instance()}#{uuid.uuid4().hex[:12]}"
    store = _store()
    with store.transaction():
        _lock(store)
        if full():
            return LINE_FULL
        if budget is not None and _reserved_mb(host) + need > budget:
            return NO_RAM
        claimed = db.claim(rid, owner, db.stamp(LEASE_SEC), need)
    if not claimed:
        return SKIPPED                       # cancelled or taken by another instance meanwhile
    slot = command_limits.Slot(current, need, enforced, on_drop=lambda: db.drop_ram(rid))
    _start_run(dict(row, lease_owner=owner), slot)
    return ADMITTED


class Refused(Exception):
    """A Self-check run that may not take its RAM (``selfcheck_slot``): ``reason`` is a
    ``command_limits`` refusal reason, ``detail`` the caller's cancel answer."""

    def __init__(self, reason: str, detail: str | None = None):
        super().__init__(detail or reason)
        self.reason, self.detail = reason, detail

    @property
    def text(self) -> str:
        return command_limits.REFUSAL_TEXT.get(self.reason, self.reason)

    def code(self, prefix: str) -> str:
        return f"{prefix}_{self.reason}"


def _set_selfcheck_ram(run_id: str, ram_mb: int | None) -> None:
    _store()._execute("UPDATE tr_self_check_runs SET command_ram_mb = ? WHERE self_check_run_id = ?",
                      [ram_mb, run_id])


def selfcheck_slot(run_id: str, *, wait_sec: float,
                   cancelled: Optional[Callable[[], object]] = None) -> "command_limits.Slot":
    """The Self-check run ``run_id`` (claimed by its own queue: order and CPU reservation) is
    admitted on the ``selfcheck`` line: under the controller's lock, the line's concurrency
    (TR approval requests and admitted Self-check runs together) and the RAM budget must have room;
    it waits while they do not, up to ``wait_sec``. Stored on its row (``command_ram_mb``), so every
    instance counts it; given back by the slot's release. Raises ``Refused`` (DISABLED /
    OVER_BUDGET at once, CANCELLED with ``cancelled()``'s answer, WAIT_EXPIRED)."""
    deadline = time.monotonic() + max(0.0, float(wait_sec))
    host = _host()
    try:
        _set_selfcheck_ram(run_id, None)     # a run put back in its queue is admitted again
    except Exception:  # noqa: BLE001 -- the admission below writes it again
        _log.warning("selfcheck %s: clearing its admission failed", run_id, exc_info=True)
    while True:
        current = command_limits.limits(command_limits.SELFCHECK)
        if current.concurrency == 0:
            raise Refused(command_limits.DISABLED)
        enforced, budget = _budget()
        need = current.ram_mb if budget is not None else 0
        if budget is not None and need > budget:
            raise Refused(command_limits.OVER_BUDGET)
        admitted = False
        try:
            store = _store()
            with store.transaction():
                _lock(store)
                if (_line_running(command_limits.SELFCHECK, host, exclude=run_id) < current.concurrency
                        and (budget is None or _reserved_mb(host) + need <= budget)):
                    _set_selfcheck_ram(run_id, need)
                    admitted = True
        except Exception:  # noqa: BLE001 -- a store error waits like a short budget
            _log.warning("selfcheck %s: RAM admission failed; waiting", run_id, exc_info=True)
        if admitted:
            def give_back() -> None:
                _set_selfcheck_ram(run_id, 0)
                _ended({})
                wake()
            slot = command_limits.Slot(current, need, enforced,
                                       on_drop=lambda: (_set_selfcheck_ram(run_id, 0), _ended({})),
                                       on_release=give_back)
            slot.selfcheck_run = run_id
            return slot
        reason = cancelled() if cancelled is not None else None
        if reason:
            raise Refused(command_limits.CANCELLED, str(reason))
        left = deadline - time.monotonic()
        if left <= 0:
            raise Refused(command_limits.WAIT_EXPIRED)
        with _done:
            _done.wait(min(WAIT_POLL_SEC, left))


def spawn_selfcheck(slot, argv: list[str], cwd: Path, env: dict[str, str], timeout_seconds: int,
                    run_id: str, **spawn_kwargs):
    """Start the Self-check run admitted by ``selfcheck_slot`` under that slot (its worker keeps
    its own records, proof and recovery). Returns ``executor.spawn``'s answer."""
    if getattr(slot, "selfcheck_run", None) != run_id:
        raise QueueError(f"selfcheck run not admitted: {run_id}")
    from flowgate.delivery.report.self_check import executor
    return executor.spawn(list(argv), cwd, env, timeout_seconds, run_id, slot=slot, **spawn_kwargs)


def _start_run(row: dict, slot) -> None:
    rid = row["run_id"]
    with _local_lock:
        _local_runs.add(rid)
    try:
        threading.Thread(target=_execute, args=(row, slot), daemon=True,
                         name=f"command-run-{rid}").start()
    except BaseException:
        with _local_lock:
            _local_runs.discard(rid)
        slot.release()                       # the claim lapses; recovery requeues it (no spawn stamp)
        raise


def _ended(row: dict | None) -> None:
    if row is not None:
        with _done:
            _done.notify_all()


class _ClaimLost(RuntimeError):
    """The worker's claim is gone (fenced by recovery or ended): it may spawn or record nothing."""


def _record_spawn(run_id: str, owner: str):
    """``executor.spawn``'s ``record`` (the Self-check stages): the spawn stamp with the run's
    owner marker right before the first process, then each process as soon as it exists -- all
    fenced to the claim. A failing record fails the spawn (``OwnershipError``)."""
    from flowgate.delivery.report.self_check import proof

    def record(stage: str, ownership: dict) -> None:
        if stage == "spawning":
            if not db.mark_spawn_started(run_id, owner, str(ownership.get("process_owner_kind") or ""),
                                         proof.owner_marker(run_id)):
                raise _ClaimLost(run_id)
            return
        if not db.record_process(run_id, owner, ownership):
            raise _ClaimLost(run_id)

    return record


def _proof_row(row: dict, ownership: dict | None = None) -> dict:
    """The run as ``self_check.proof`` reads it (its marker scan keys on the run id)."""
    record = {
        "self_check_run_id": row["run_id"],
        "owner_marker": row.get("owner_marker"),
        "process_owner_kind": row.get("process_owner_kind"),
        "started_at": row.get("spawn_started_at") or row.get("started_at"),
        "target_pid": row.get("target_pid"), "target_start_identity": row.get("target_start_identity"),
        "supervisor_pid": row.get("supervisor_pid"),
        "supervisor_start_identity": row.get("supervisor_start_identity"),
    }
    record.update({key: value for key, value in (ownership or {}).items() if value is not None})
    return record


def _settle_tree(record: dict) -> bool:
    """A verified kill of what is still the run's own, then the whole tree proved empty."""
    from flowgate.delivery.report.self_check import proof
    try:
        return proof.terminate_tree(record).state == proof.ABSENT
    except Exception:  # noqa: BLE001 -- not proved
        _log.warning("command %s: process tree check failed", record.get("self_check_run_id"), exc_info=True)
        return False


def _unsettled_end(rid: str, owner: str, ownership: dict | None, error_code: str,
                   detail: str | None) -> dict | None:
    """The worker failed after its spawn began: end the run only when its tree is proved empty.
    Otherwise the run stays running under its claim, which lapses when this worker stops renewing;
    recovery then proves the tree again (this server, worker gone)."""
    from flowgate.delivery.report.self_check import proof
    current = db.get(rid)
    if current is None:
        return None
    record = _proof_row(current, ownership)
    if not record.get("owner_marker"):
        record["owner_marker"] = proof.owner_marker(rid)
    if _settle_tree(record):
        return db.finish(rid, owner, db.FAILED, error_code=error_code, stderr_tail=detail)
    try:
        if ownership:
            db.record_process(rid, owner, ownership)
        db.note_recovery(rid, owner, proof.TREE_UNPROVEN)
    except Exception:  # noqa: BLE001
        _log.warning("command %s: storing its process records failed", rid, exc_info=True)
    _log.warning("command %s: processes not proved gone; left to recovery", rid)
    return None


def _execute(row: dict, slot) -> dict | None:
    """Spawn the claimed request under its slot, keep the claim, record the end."""
    from flowgate.delivery.report.self_check import executor, proof

    rid, owner = row["run_id"], row["lease_owner"]
    cancel_event = threading.Event()
    with _local_lock:
        _local_cancel[rid] = cancel_event
        _local_runs.add(rid)
    stop = threading.Event()
    control_box: list = []

    def keep() -> None:
        while not stop.wait(max(1.0, LEASE_SEC / 3.0)):
            try:
                state = db.renew(rid, owner, db.stamp(LEASE_SEC))
            except Exception:  # noqa: BLE001 -- retried on the next beat
                _log.warning("command %s: lease renewal failed", rid, exc_info=True)
                continue
            if state is None or state["cancel_requested"]:
                cancel_event.set()
            if cancel_event.is_set() and control_box:
                control_box[0].cancel()

    keeper = threading.Thread(target=keep, daemon=True, name=f"command-lease-{rid}")
    keeper.start()
    final = None
    try:
        try:
            env = _resolve_env(row.get("env_ref"))
        except QueueError as exc:
            final = db.finish(rid, owner, db.FAILED, error_code=str(exc))
            return final
        env[proof.MARKER_ENV] = rid          # every process of the run carries it (tree proof)
        try:
            control, _ownership = executor.spawn(list(row["argv"]), Path(row["cwd"]), env,
                                                 int(row["timeout_seconds"] or 0), rid,
                                                 job_name=proof.job_name(rid),
                                                 record=_record_spawn(rid, owner), slot=slot)
        except executor.OwnershipError as exc:
            detail = f"{type(exc).__name__}: {exc}"
            _log.warning("command %s: spawn failed: %s", rid, detail)
            if not exc.created:              # no process was made (fenced: a lost claim writes nothing)
                final = db.finish(rid, owner, db.FAILED, error_code=SPAWN_FAILED, stderr_tail=detail)
            else:
                final = _unsettled_end(rid, owner, exc.ownership, SPAWN_FAILED, detail)
            return final
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"
            _log.warning("command %s: spawn failed: %s", rid, detail)
            final = _unsettled_end(rid, owner, None, SPAWN_FAILED, detail)
            return final
        control_box.append(control)
        if cancel_event.is_set():
            control.cancel()
        try:
            result = executor.wait(control, int(row["timeout_seconds"] or 0), cancel_event)
        finally:
            control.close()
        if result.cancelled or cancel_event.is_set():
            status, code = db.CANCELLED, CANCELLED
        elif result.memory_exceeded:
            status, code = db.FAILED, MEMORY_EXCEEDED
        elif result.timed_out:
            status, code = db.FAILED, TIMED_OUT
        else:
            status, code = db.COMPLETED, None
        stderr = result.stderr_tail
        if result.memory_exceeded:
            stderr = (stderr or "") + "\n" + command_limits.memory_note(slot)
        final = db.finish(rid, owner, status, exit_code=result.exit_code, timed_out=result.timed_out,
                          memory_exceeded=result.memory_exceeded, stdout_tail=result.stdout_tail,
                          stderr_tail=stderr, error_code=code,
                          # Measured where the target starts, from its start to its exit (the
                          # queue wait, the spawn handshake and the cleanup after the exit are not in it),
                          # and its output lines as written
                          duration_ms=getattr(result, "duration_ms", None),
                          stdout_raw=getattr(result, "stdout_raw", None),
                          stderr_raw=getattr(result, "stderr_raw", None))
        return final
    except Exception as exc:  # noqa: BLE001
        _log.warning("command %s: run failed", rid, exc_info=True)
        # A card command whose process already ran (its owner went away, e.g. a restart) is
        # interrupted, not a spawn failure. Other lines keep their code.
        code = INTERRUPTED if control_box and row.get("cmd_line") == command_limits.CARD else SPAWN_FAILED
        final = _unsettled_end(rid, owner, None, code, f"{type(exc).__name__}: {exc}")
        return final
    finally:
        stop.set()
        slot.release()
        with _local_lock:
            _local_cancel.pop(rid, None)
            _local_runs.discard(rid)
        _ended(final or {})
        wake()


# ── maintenance ─────────────────────────────────────────────────────────────

def _owner_instance(lease_owner: str | None) -> str | None:
    return db.claim_of(lease_owner).partition("#")[0] or None


def _recover(row: dict, early: bool = False) -> str:
    """One lapsed run, by the Self-check release rule. Returns ``kept`` (nothing written),
    ``held`` (not proved; the reason is noted), ``requeued`` or ``ended``.

    1. The owning server first, read only: another server alive or unproven is never fenced;
       this server counts only when the run's worker thread is gone.
    2. The fence (``command_runs.fence``): the old worker can stamp, record or end nothing more.
    3. No spawn stamp -> nothing ran -> back to the queue (a cancel asked -> ``cancelled``).
       Stamped -> verified kill of what is still the run's own, the tree proved empty, the
       server and the tree checked again, then ``cancelled`` or ``failed(command_interrupted)``;
       never queued again.

    ``early``: the claim has not lapsed yet; only a run of another server proved dead is fenced."""
    from flowgate.delivery.report.self_check import proof

    rid, current = row["run_id"], row.get("lease_owner")
    instance = _owner_instance(current)
    self_owned = instance is not None and instance == _instance()
    if early and (self_owned or instance is None):
        return "kept"
    if self_owned:
        with _local_lock:
            if rid in _local_runs:
                return "kept"                # this server's worker still drives it (renewal late)
    else:
        server = proof.owner_server_state(instance)
        if server.state == proof.MATCH:
            return "kept"                    # its server is alive: never fenced from here
        if not server.gone:
            db.note_recovery(rid, current, server.reason or proof.OWNER_SERVER_UNPROVEN)
            return "held"
    fenced_row = db.fence(rid, current, lapsed_only=not early)
    if fenced_row is None:
        return "kept"
    fenced = fenced_row["lease_owner"]
    if not fenced_row.get("spawn_started_at"):
        if db.requeue(rid, fenced) is not None:
            return "requeued"
        ended = db.finish_recovered(rid, fenced, INTERRUPTED, CANCELLED)   # a cancel was asked
        _ended(ended)
        return "ended" if ended is not None else "kept"
    record = _proof_row(fenced_row)
    reason = None
    if not _settle_tree(record):
        reason = proof.TREE_UNPROVEN
    elif not self_owned and not proof.owner_server_state(instance).gone:
        reason = proof.OWNER_SERVER_UNPROVEN
    elif proof.tree_state(record).state != proof.ABSENT:
        reason = proof.TREE_UNPROVEN
    if reason is not None:
        db.note_recovery(rid, fenced, reason)
        return "held"
    ended = db.finish_recovered(rid, fenced, INTERRUPTED, CANCELLED)
    _ended(ended)
    return "ended" if ended is not None else "kept"


FORCE_ENDED = "command_force_ended"


def force_end(line: str, request_id: str, actor_user_id: str | None = None) -> dict | None:
    """Force-end one waiting or running request from the command execution screen. It ends now,
    whatever state it is in and whoever holds it -- no owner-server or tree proof is asked for, so
    a run left behind by a server that went away is cleared too. A waiting request is cancelled; a
    running one is told to stop, what is still provably its own on this host is killed (best
    effort) and the row is ended ``cancelled`` (``command_force_ended``), giving its line's room and
    its RAM back. ``selfcheck`` rows are Self-check runs (``self_check.queue.force_end``) or TR
    approval requests. Returns the row as it ended up; None = no such request."""
    if line == command_limits.SELFCHECK and db.get(request_id) is None:
        from flowgate.delivery.report.self_check import queue as selfcheck_queue
        ended = selfcheck_queue.force_end(request_id, actor_user_id)
    else:
        ended = _force_end_command(request_id)
    _ended(ended or {})
    wake()
    return ended


def _force_end_command(run_id: str) -> dict | None:
    row = db.get(run_id)
    if row is None or row["status"] in db.TERMINAL:
        return row
    if row["status"] == db.QUEUED:
        ended = db.end_queued(run_id, db.CANCELLED, FORCE_ENDED, cancel=True)
        if ended is not None:
            return ended
        row = db.get(run_id) or row
    if row["status"] != db.RUNNING:
        return row
    db.request_cancel(run_id)
    with _local_lock:
        event = _local_cancel.get(run_id)
    if event is not None:
        event.set()
    if row.get("spawn_started_at") and row.get("host_node_key") in (None, _host()):
        record = _proof_row(row)
        try:
            from flowgate.delivery.report.self_check import proof
            proof.terminate_tree(record, wait=2.0)
        except Exception:  # noqa: BLE001 -- the operator ends it anyway
            _log.warning("command %s: killing its processes before the forced end failed", run_id, exc_info=True)
    return db.force_end(run_id, FORCE_ENDED) or db.get(run_id)


def cancel_source(source_ref: str) -> list[dict]:
    """Cancel every queued / running request of ``source_ref`` (a card run nobody waits for
    any more). A running one whose owning server is proved dead is recovered at once instead of
    after its lease, so it frees its line now. Returns the rows as they ended up."""
    return _cancel_rows(db.by_source(source_ref))


def cancel_where(wanted: Callable[[dict], object]) -> list[dict]:
    """``cancel_source`` for the queued / running requests of this host that ``wanted(row)`` picks."""
    return _cancel_rows([row for row in db.open_requests(_host()) if wanted(row)])


def _cancel_rows(rows: list[dict]) -> list[dict]:
    out = []
    for row in rows:
        rid = row["run_id"]
        cancel(rid)
        current = db.get(rid)
        if current is not None and current["status"] == db.RUNNING:
            try:
                _recover(current, early=True)
            except Exception:  # noqa: BLE001 -- maintenance recovers it after its lease
                _log.warning("command %s: early recovery failed", rid, exc_info=True)
            current = db.get(rid)
        if current is not None:
            out.append(current)
    return out


def maintain() -> dict:
    """Lapsed claims (restart recovery, ``_recover``) and the wait limit, for this host."""
    host = _host()
    out = {"requeued": 0, "ended": 0, "held": 0, "kept": 0, "expired": 0}
    for row in db.lapsed(host):
        try:
            out[_recover(row)] += 1
        except Exception:  # noqa: BLE001 -- one row never stops the others
            _log.warning("command %s: recovery failed", row.get("run_id"), exc_info=True)
    for row in db.waiting_since(host, db.stamp(-command_limits.wait_limit_sec())):
        if db.end_queued(row["run_id"], db.FAILED, WAIT_EXPIRED) is not None:
            out["expired"] += 1
            _ended({})
    if out["requeued"]:
        wake()
    return out


# ── status lists ────────────────────────────────────────────────────────────

def _item(request_id: str, line: str, summary: str | None, status: str,
          enqueued_at: str | None, started_at: str | None) -> dict:
    return {"request_id": request_id, "line": line, "summary": summary, "status": status,
            "enqueued_at": enqueued_at, "started_at": started_at}


def order_items(items: list[dict], limit: int = db.LIST_LIMIT) -> list[dict]:
    """Oldest first by ``enqueued_at`` (a stable sort: equal stamps keep the order they were read in,
    the queue order), at most ``limit``."""
    return sorted(items, key=lambda i: (i.get("enqueued_at") is None, i.get("enqueued_at") or ""))[:max(0, int(limit))]


_SC_COLUMNS = "self_check_run_id, program, args_json, status, enqueued_at, created_at, started_at"
_SC_ORDER = " ORDER BY COALESCE(enqueued_at, created_at), self_check_run_id"


def _selfcheck_item(row: dict, status: str) -> dict:
    try:
        args = json.loads(row.get("args_json") or "[]")
    except ValueError:
        args = []
    return _item(row["self_check_run_id"], command_limits.SELFCHECK,
                 db.summary([row.get("program") or "", *args]), status,
                 row.get("enqueued_at") or row.get("created_at"), row.get("started_at"))


def _selfcheck_items(host: str, limit: int, refs: set[str]) -> tuple[list[dict], list[dict]]:
    """Self-check's waiting and running lists, each read on its own. A run claimed but still
    waiting for RAM (``refs``) is read by id and listed as waiting; both lists are ordered and
    capped after that."""
    from flowgate.infra.db.connection import get_store
    store = get_store()
    limit = max(0, int(limit))
    queued = store._fetch_all(
        f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status = 'queued' AND cancel_requested = 0"
        + _SC_ORDER + f" LIMIT {limit}") or []
    active = store._fetch_all(
        f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status IN ('pending', 'running')"
        " AND (host_node_key = ? OR host_node_key IS NULL)" + _SC_ORDER + f" LIMIT {limit + len(refs)}",
        [host]) or []
    claimed: list[dict] = []
    ids = sorted(refs)
    for at in range(0, len(ids), 200):
        chunk = ids[at:at + 200]
        claimed += store._fetch_all(
            f"SELECT {_SC_COLUMNS} FROM tr_self_check_runs WHERE status IN ('pending', 'running')"
            " AND self_check_run_id IN (" + ", ".join("?" for _ in chunk) + ")", chunk) or []
    waiting = [_selfcheck_item(r, "queued") for r in queued] + [_selfcheck_item(r, "queued") for r in claimed]
    running = [_selfcheck_item(r, "running") for r in active if r["self_check_run_id"] not in refs]
    return order_items(waiting, limit), order_items(running, limit)


def lists(waiting_slot_refs: set[str] | None = None, limit: int = db.LIST_LIMIT) -> dict[str, dict]:
    """Per line ``{"waiting": [...], "running": [...]}`` (oldest first, at most ``limit`` each).
    Self-check from its queue rows; the other lines from ``command_runs`` of this host, read per
    line and state. A Self-check run claimed but still waiting for RAM (``waiting_slot_refs``)
    is listed as waiting."""
    host = _host()
    out = {line: {"waiting": [], "running": []} for line in command_limits.LINES}
    try:
        waiting, running = _selfcheck_items(host, limit, set(waiting_slot_refs or ()))
        out[command_limits.SELFCHECK] = {"waiting": waiting, "running": running}
    except Exception:  # noqa: BLE001 -- a status read never fails on a list
        _log.warning("reading the Self-check queue list failed", exc_info=True)
    try:
        for line in QUEUE_LINES:
            for state, key in ((db.QUEUED, "waiting"), (db.RUNNING, "running")):
                out[line][key] = order_items(
                    out[line][key]
                    + [_item(row["run_id"], row["cmd_line"], row["summary"], row["status"],
                             row["enqueued_at"], row["started_at"]) for row in db.active(host, line, state, limit)],
                    limit)
    except Exception:  # noqa: BLE001
        _log.warning("reading the command queue list failed", exc_info=True)
    return out


def queued_counts() -> dict[str, int]:
    """This host's queued requests per line (``command_runs``)."""
    from flowgate.infra.db.connection import get_store
    try:
        rows = get_store()._fetch_all(
            "SELECT cmd_line, COUNT(*) AS n FROM command_runs WHERE status = 'queued' AND host_node_key = ?"
            " GROUP BY cmd_line", [_host()]) or []
    except Exception:  # noqa: BLE001
        return {}
    return {row["cmd_line"]: int(row["n"] or 0) for row in rows}



def usage(limit: int = db.LIST_LIMIT) -> dict:
    """What runs and waits on this host, read from the queue rows (the command execution screen):
    per line running / waiting counts, the RAM taken from the budget and the lists. A Self-check
    run claimed by its queue but not yet given its RAM (``command_ram_mb`` NULL) counts as waiting."""
    host = _host()
    running = {line: 0 for line in command_limits.LINES}
    waiting = {line: 0 for line in command_limits.LINES}
    for line, count in db.running_counts(host).items():
        if line in running:
            running[line] += count
    for line, count in queued_counts().items():
        if line in waiting:
            waiting[line] += count
    ram_waiting: list[str] = []
    try:
        from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
        rows = _store()._fetch_all(
            f"SELECT self_check_run_id FROM tr_self_check_runs WHERE {_SC_ACTIVE} AND command_ram_mb IS NULL",
            [host]) or []
        ram_waiting = [row["self_check_run_id"] for row in rows]
        running[command_limits.SELFCHECK] += db_runs.host_active_runs(host, exclude=ram_waiting)
        waiting[command_limits.SELFCHECK] += db_runs.count_queued() + len(ram_waiting)
    except Exception:  # noqa: BLE001 -- a status read never fails on the Self-check rows
        _log.warning("reading the Self-check counts failed", exc_info=True)
    return {"running": running, "waiting": waiting, "reserved_mb": _reserved_mb(host),
            "lists": lists(set(ram_waiting), limit)}
