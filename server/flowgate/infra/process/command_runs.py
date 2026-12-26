"""The command run queue rows (migration 221, ``command_runs``).

One row per command request of the AI, card and test lines and of TR approval validation
(``selfcheck``; Self-check runs keep their own rows in ``tr_self_check_runs``). Status: queued -> running -> completed | failed | cancelled.
A running row belongs to the claim in ``lease_owner`` until ``lease_until``; every write of the
worker is fenced to that claim. The worker stamps the spawn before its first process
(``mark_spawn_started``), records each process right after it exists (``record_process``) and starts the
command itself under the row's lock (``hold_claim``).
Recovery takes a lapsed row over by moving ``lease_owner`` to ``recovering:<old claim>`` (``fence``):
the old worker's writes no longer match, and every recovery write is fenced to that value.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_c = tables.command_runs.c

QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED = "queued", "running", "completed", "failed", "cancelled"
TERMINAL = (COMPLETED, FAILED, CANCELLED)
TAIL_CHARS = 64 * 1024        # the executor keeps the last 64 KiB of each stream
SUMMARY_CHARS = 200
LIST_LIMIT = 50

_COLUMNS = (
    _c.run_id, _c.cmd_line, _c.source_ref, _c.host_node_key, _c.argv_json, _c.cwd, _c.env_ref, _c.summary,
    _c.timeout_seconds, _c.status, _c.cancel_requested, _c.exit_code, _c.timed_out, _c.memory_exceeded,
    _c.stdout_tail, _c.stderr_tail, _c.error_code, _c.slot_id, _c.lease_owner, _c.lease_until, _c.supervisor_pid,
    _c.supervisor_start_identity, _c.target_pid, _c.target_start_identity, _c.requeue_count, _c.queue_order,
    _c.requested_by, _c.enqueued_at, _c.started_at, _c.finished_at, _c.created_at, _c.updated_at, _c.owner_marker,
    _c.process_owner_kind, _c.spawn_started_at, _c.recovery_reason, _c.ram_mb, _c.duration_ms)
RECOVERING_PREFIX = "recovering:"


def _equals(column, value):
    """``column = value`` of a nullable column (SQLite: ``run_id`` too). None matches no row, where ``== None``
    would be IS NULL."""
    return sa.null() if value is None else column == value


def _below(column, value):
    """``column < value`` as SQL compares it: None matches no row, where SQLAlchemy would raise."""
    return sa.null() if value is None else column < value


def stamp(offset_sec: float = 0.0) -> str:
    """``now_iso`` format (comparable as text with ``lease_until`` / ``enqueued_at``)."""
    return (datetime.fromisoformat(now_iso()) + timedelta(seconds=offset_sec)).isoformat(timespec="seconds")


def _order() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _tail(text: str | None) -> str | None:
    if text is None:
        return None
    return text[-TAIL_CHARS:]


def _row(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    try:
        out["argv"] = json.loads(out.get("argv_json") or "[]")
    except ValueError:
        out["argv"] = []
    for flag in ("cancel_requested", "timed_out", "memory_exceeded"):
        out[flag] = bool(int(out.get(flag) or 0))
    return out


def summary(argv: list[str]) -> str:
    text = " ".join(str(part) for part in argv)
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 1] + "…"


def create(run_id: str, line: str, host: str, argv: list[str], cwd: str, *, env_ref: str | None,
           timeout_seconds: int, source_ref: str | None, requested_by: str | None,
           status: str = QUEUED, error_code: str | None = None) -> dict:
    now = now_iso()
    finished = now if status in TERMINAL else None
    get_store()._execute(sa.insert(tables.command_runs).values(
        run_id=run_id, cmd_line=line, source_ref=source_ref, host_node_key=host,
        argv_json=json.dumps(list(argv), ensure_ascii=False), cwd=cwd, env_ref=env_ref, summary=summary(argv),
        timeout_seconds=int(timeout_seconds), status=status, error_code=error_code, queue_order=_order(),
        requested_by=requested_by, enqueued_at=now, finished_at=finished, created_at=now, updated_at=now))
    return get(run_id)


def get(run_id: str) -> dict | None:
    return _row(get_store()._fetch_one(sa.select(*_COLUMNS).where(_equals(_c.run_id, run_id))))


def next_queued(line: str, host: str) -> dict | None:
    """The line's oldest waiting request on this host."""
    return _row(get_store()._fetch_one(
        sa.select(*_COLUMNS)
        .where(_c.status == "queued", _c.cancel_requested == 0, _c.cmd_line == line, _c.host_node_key == host)
        .order_by(_c.queue_order, _c.run_id).limit(1)))


def claim(run_id: str, owner: str, lease_until: str, ram_mb: int) -> bool:
    """Queued -> running with the RAM it takes from the budget (``command_queue._admit``, under its lock)."""
    now = now_iso()
    return bool(get_store()._execute_affected(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "queued", _c.cancel_requested == 0)
        .values(status="running", lease_owner=owner, lease_until=lease_until, ram_mb=int(ram_mb),
                started_at=now, updated_at=now)))


def drop_ram(run_id: str) -> None:
    """The run has no RAM ceiling after all: its RAM goes back to the budget."""
    get_store()._execute(sa.update(tables.command_runs).where(_equals(_c.run_id, run_id)).values(ram_mb=0))


def running_count(host: str, line: str) -> int:
    """Running requests (processes) of the line on this host."""
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("n")).select_from(tables.command_runs)
        .where(_c.status == "running", _c.host_node_key == host, _c.cmd_line == line)) or {}
    return int(row.get("n") or 0)


def running_counts(host: str) -> dict[str, int]:
    rows = get_store()._fetch_all(
        sa.select(_c.cmd_line, sa.func.count().label("n"))
        .where(_c.status == "running", _c.host_node_key == host).group_by(_c.cmd_line)) or []
    return {row["cmd_line"]: int(row["n"] or 0) for row in rows}


def reserved_mb(host: str) -> int:
    """RAM the running rows of this host took from the budget."""
    row = get_store()._fetch_one(
        sa.select(sa.func.coalesce(sa.func.sum(_c.ram_mb), 0).label("n"))
        .where(_c.status == "running", _c.host_node_key == host)) or {}
    return int(row.get("n") or 0)


def _update_running(values: dict, *held) -> bool:
    """Write ``values`` to the running row that meets ``held``; False = there is none. The stamps have whole
    seconds, so a repeated write can hold the row's own values: the row is matched, not counted."""
    held = (_c.status == "running", *held)
    return bool(get_store()._execute_matched(
        sa.update(tables.command_runs).where(*held).values(values), sa.select(_c.run_id).where(*held)))


def renew(run_id: str, owner: str, lease_until: str) -> dict | None:
    """Renew the claim; returns ``{cancel_requested}`` or None when the claim is gone."""
    if not _update_running({"lease_until": lease_until},
                           _equals(_c.run_id, run_id), _equals(_c.lease_owner, owner)):
        return None
    row = get_store()._fetch_one(sa.select(_c.cancel_requested).where(_equals(_c.run_id, run_id))) or {}
    return {"cancel_requested": bool(int(row.get("cancel_requested") or 0))}


def claim_state(run_id: str, owner: str) -> dict | None:
    """What ``renew`` returns, read without renewing the claim."""
    row = get_store()._fetch_one(
        sa.select(_c.cancel_requested)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, owner)))
    return {"cancel_requested": bool(int(row["cancel_requested"] or 0))} if row else None


def mark_spawn_started(run_id: str, owner: str, process_owner_kind: str, owner_marker: str) -> bool:
    """The spawn stamp, written right before the first process is made (fenced to the claim).
    False = the claim is gone or a cancel was asked: nothing may be spawned. A cancel after this is seen by
    ``hold_claim``. A stamped row is never queued again."""
    now = now_iso()
    return bool(get_store()._execute_affected(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, owner),
               _c.cancel_requested == 0)
        .values(process_owner_kind=process_owner_kind, owner_marker=owner_marker, spawn_started_at=now,
                updated_at=now)))


def hold_claim(run_id: str, owner: str) -> bool:
    """First statement of the transaction the command is started in: the row stays locked until that transaction
    ends, so a cancel, a forced end or a recovery either came first -- False: the command must not start -- or
    waits until the command was started. The write only takes the lock; the state is read after it (an UPDATE's own
    count is no answer: MySQL counts a row whose values stay the same as 0)."""
    get_store()._execute_affected(
        sa.update(tables.command_runs).where(_equals(_c.run_id, run_id)).values(updated_at=now_iso()))
    state = claim_state(run_id, owner)
    return state is not None and not state["cancel_requested"]


def record_process(run_id: str, owner: str, ownership: dict) -> bool:
    """Store what the spawn knows of its processes (each one right after it exists). Only the
    known fields are written, so a later stage never clears an earlier record."""
    fields = {key: ownership[key] for key in ("process_owner_kind", "supervisor_pid", "supervisor_start_identity",
                                              "target_pid", "target_start_identity")
              if ownership.get(key) is not None}
    if not fields:
        return True
    return _update_running({**fields, "updated_at": now_iso()},
                           _equals(_c.run_id, run_id), _equals(_c.lease_owner, owner))


def note_recovery(run_id: str, owner: str | None, reason: str | None) -> None:
    """Why a lapsed run is still held (``owner_server_unproven``, ``tree_unproven``...)."""
    get_store()._execute(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, owner))
        .values(recovery_reason=reason, updated_at=now_iso()))


def _b64(data: bytes | None) -> str | None:
    return None if data is None else base64.b64encode(bytes(data)).decode("ascii")


def finish(run_id: str, owner: str | None, status: str, *, exit_code: int | None = None,
           timed_out: bool = False, memory_exceeded: bool = False, stdout_tail: str | None = None,
           stderr_tail: str | None = None, error_code: str | None = None,
           duration_ms: int | None = None, stdout_raw: bytes | None = None,
           stderr_raw: bytes | None = None) -> dict | None:
    """End a running row, fenced to the claim ``owner`` (the worker's). ``duration_ms``: how long the
    command's process ran from its start to its exit; None when no process ran.
    ``stdout_raw`` / ``stderr_raw``: each stream's last lines as the bytes written (see
    ``executor.output_lines``), kept apart from the row's columns (``output_raw``)."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, owner))
        .values(status=status, exit_code=exit_code, timed_out=int(timed_out), memory_exceeded=int(memory_exceeded),
                stdout_tail=_tail(stdout_tail), stderr_tail=_tail(stderr_tail), error_code=error_code,
                duration_ms=None if duration_ms is None else int(duration_ms), stdout_raw_b64=_b64(stdout_raw),
                stderr_raw_b64=_b64(stderr_raw), lease_until=None, finished_at=now, updated_at=now))
    return get(run_id) if affected else None


def output_raw(run_id: str) -> tuple[bytes | None, bytes | None]:
    """``(stdout, stderr)`` of a finished run as the bytes the command wrote (each stream's last
    ``executor.OUTPUT_LINES`` lines). Not in ``_COLUMNS``: the rows the queue polls and lists stay small.
    None where the run kept none (no process, a recovered end, a row from before migration 232)."""
    row = get_store()._fetch_one(
        sa.select(_c.stdout_raw_b64, _c.stderr_raw_b64).where(_equals(_c.run_id, run_id))) or {}
    out = []
    for key in ("stdout_raw_b64", "stderr_raw_b64"):
        value = row.get(key)
        try:
            out.append(None if value is None else base64.b64decode(str(value).encode("ascii"), validate=True))
        except (ValueError, UnicodeEncodeError):
            out.append(None)
    return out[0], out[1]


def end_queued(run_id: str, status: str, error_code: str | None, cancel: bool = False) -> dict | None:
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.command_runs).where(_equals(_c.run_id, run_id), _c.status == "queued")
        .values(status=status, error_code=error_code, cancel_requested=1 if cancel else _c.cancel_requested,
                finished_at=now, updated_at=now))
    return get(run_id) if affected else None


def request_cancel(run_id: str) -> bool:
    return _update_running({"cancel_requested": 1, "updated_at": now_iso()}, _equals(_c.run_id, run_id))


FORCE_ENDED_PREFIX = "force_ended:"


def force_end(run_id: str, error_code: str) -> dict | None:
    """Force-end a running row from the command execution screen, whoever holds its claim.
    The claim moves
    to ``force_ended:<claim>`` so a worker still alive can renew, record or end nothing more; its
    RAM goes back to the budget. None = the row is not running."""
    now = now_iso()
    row = get(run_id)
    if row is None or row["status"] != RUNNING:
        return None
    affected = get_store()._execute_affected(
        sa.update(tables.command_runs).where(_equals(_c.run_id, run_id), _c.status == "running")
        .values(status="cancelled", error_code=error_code, cancel_requested=1,
                lease_owner=FORCE_ENDED_PREFIX + claim_of(row.get("lease_owner")), lease_until=None, ram_mb=0,
                recovery_reason="force_ended_by_user", finished_at=now, updated_at=now))
    return get(run_id) if affected else None


# ── recovery (every write fenced to the recovery claim) ─────────────────────

def recovery_owner(owner: str | None) -> str:
    owner = owner or ""
    return owner if owner.startswith(RECOVERING_PREFIX) else RECOVERING_PREFIX + owner


def claim_of(owner: str | None) -> str:
    """The worker's claim behind a (possibly fenced) ``lease_owner``."""
    owner = owner or ""
    return owner[len(RECOVERING_PREFIX):] if owner.startswith(RECOVERING_PREFIX) else owner


def fence(run_id: str, owner: str, lapsed_only: bool = True) -> dict | None:
    """Take a lapsed run over for recovery: ``lease_owner`` -> ``recovering:<claim>``, so the old
    worker can stamp, record or end nothing any more. A row already fenced is returned as it is.
    None = the row ended, was renewed or was taken over meanwhile. ``lapsed_only=False``: the
    claim need not have lapsed (its owning server is proved dead, ``command_queue.cancel_source``)."""
    fenced = recovery_owner(owner)
    if fenced != owner:
        now = now_iso()
        held = [_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, owner)]
        if lapsed_only:
            held.append(_c.lease_until < now)
        if not get_store()._execute_affected(
                sa.update(tables.command_runs).where(*held).values(lease_owner=fenced, updated_at=now)):
            return None
    row = get(run_id)
    if row is None or row["status"] != RUNNING or row.get("lease_owner") != fenced:
        return None
    return row


def requeue(run_id: str, fenced: str) -> dict | None:
    """A recovered run that never began a spawn back to the queue (order kept, wait clock
    restarted). Not when a spawn was stamped (its command may have run) or a cancel is asked."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, fenced),
               _c.spawn_started_at.is_(None), _c.cancel_requested == 0)
        .values(status="queued", lease_owner=None, lease_until=None, ram_mb=0, supervisor_pid=None,
                supervisor_start_identity=None, target_pid=None, target_start_identity=None,
                process_owner_kind=None, owner_marker=None, recovery_reason=None, started_at=None,
                requeue_count=_c.requeue_count + 1, enqueued_at=now, updated_at=now))
    return get(run_id) if affected else None


def finish_recovered(run_id: str, fenced: str, interrupted_code: str, cancelled_code: str) -> dict | None:
    """End a recovered run: ``cancelled`` when a cancel was asked (read in the same statement, so a
    cancel that lands during recovery is not lost), else ``failed`` with ``interrupted_code``."""
    now = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.command_runs)
        .where(_equals(_c.run_id, run_id), _c.status == "running", _equals(_c.lease_owner, fenced))
        .values(status=sa.case((_c.cancel_requested == 1, "cancelled"), else_="failed"),
                error_code=sa.case((_c.cancel_requested == 1, cancelled_code), else_=interrupted_code),
                lease_until=None, finished_at=now, updated_at=now))
    return get(run_id) if affected else None


def lapsed(host: str) -> list[dict]:
    """Running rows of this host whose claim lapsed (their worker stopped renewing), fenced
    ones included (recovery not finished)."""
    rows = get_store()._fetch_all(
        sa.select(*_COLUMNS)
        .where(_c.status == "running", _c.host_node_key == host, _c.lease_until < now_iso())) or []
    return [_row(r) for r in rows]


def by_source(source_ref: str) -> list[dict]:
    """Queued and running rows of one ``source_ref`` (a card run's requests)."""
    rows = get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_equals(_c.source_ref, source_ref), _c.status.in_(["queued", "running"]))
        .order_by(_c.queue_order, _c.run_id)) or []
    return [_row(r) for r in rows]


def open_requests(host: str) -> list[dict]:
    """Queued and running rows of this host, oldest first."""
    rows = get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_c.host_node_key == host, _c.status.in_(["queued", "running"]))
        .order_by(_c.queue_order, _c.run_id)) or []
    return [_row(r) for r in rows]


def waiting_since(host: str, cutoff: str) -> list[dict]:
    rows = get_store()._fetch_all(
        sa.select(*_COLUMNS)
        .where(_c.status == "queued", _c.host_node_key == host, _below(_c.enqueued_at, cutoff))) or []
    return [_row(r) for r in rows]


def active(host: str, line: str, status: str, limit: int = LIST_LIMIT) -> list[dict]:
    """This host's oldest ``limit`` rows of one line in one state (the status lists). Read per
    line and state, so a long queue of one line never hides another line's rows."""
    rows = get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_c.status == status, _c.cmd_line == line, _c.host_node_key == host)
        .order_by(_c.enqueued_at, _c.queue_order, _c.run_id).limit(max(0, int(limit)))) or []
    return [_row(r) for r in rows]

