"""The command run queue rows (migration 221, ``command_runs``).

One row per command request of the AI, card and test lines and of TR approval validation
(``selfcheck``; Self-check runs keep their own rows in ``tr_self_check_runs``). Status: queued -> running -> completed | failed | cancelled.
A running row belongs to the claim in ``lease_owner`` until ``lease_until``; every write of the
worker is fenced to that claim. The worker stamps the spawn before its first process
(``mark_spawn_started``) and records each process right after it exists (``record_process``).
Recovery takes a lapsed row over by moving ``lease_owner`` to ``recovering:<old claim>`` (``fence``):
the old worker's writes no longer match, and every recovery write is fenced to that value.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from flowgate.infra.db.connection import get_store, now_iso

QUEUED, RUNNING, COMPLETED, FAILED, CANCELLED = "queued", "running", "completed", "failed", "cancelled"
TERMINAL = (COMPLETED, FAILED, CANCELLED)
TAIL_CHARS = 64 * 1024        # the executor keeps the last 64 KiB of each stream
SUMMARY_CHARS = 200
LIST_LIMIT = 50

_COLUMNS = (
    "run_id, cmd_line, source_ref, host_node_key, argv_json, cwd, env_ref, summary, timeout_seconds,"
    " status, cancel_requested, exit_code, timed_out, memory_exceeded, stdout_tail, stderr_tail,"
    " error_code, slot_id, lease_owner, lease_until, supervisor_pid, supervisor_start_identity,"
    " target_pid, target_start_identity, requeue_count, queue_order, requested_by, enqueued_at,"
    " started_at, finished_at, created_at, updated_at, owner_marker, process_owner_kind, spawn_started_at,"
    " recovery_reason, ram_mb, duration_ms")
RECOVERING_PREFIX = "recovering:"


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
    get_store()._execute(
        "INSERT INTO command_runs (run_id, cmd_line, source_ref, host_node_key, argv_json, cwd, env_ref,"
        " summary, timeout_seconds, status, error_code, queue_order, requested_by, enqueued_at,"
        " finished_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [run_id, line, source_ref, host, json.dumps(list(argv), ensure_ascii=False), cwd, env_ref,
         summary(argv), int(timeout_seconds), status, error_code, _order(), requested_by, now, finished,
         now, now])
    return get(run_id)


def get(run_id: str) -> dict | None:
    return _row(get_store()._fetch_one(f"SELECT {_COLUMNS} FROM command_runs WHERE run_id = ?", [run_id]))


def next_queued(line: str, host: str) -> dict | None:
    """The line's oldest waiting request on this host."""
    return _row(get_store()._fetch_one(
        f"SELECT {_COLUMNS} FROM command_runs WHERE status = 'queued' AND cancel_requested = 0"
        " AND cmd_line = ? AND host_node_key = ? ORDER BY queue_order, run_id LIMIT 1", [line, host]))


def claim(run_id: str, owner: str, lease_until: str, ram_mb: int) -> bool:
    """Queued -> running with the RAM it takes from the budget (``command_queue._admit``, under its lock)."""
    now = now_iso()
    return bool(get_store()._execute_affected(
        "UPDATE command_runs SET status = 'running', lease_owner = ?, lease_until = ?, ram_mb = ?,"
        " started_at = ?, updated_at = ? WHERE run_id = ? AND status = 'queued' AND cancel_requested = 0",
        [owner, lease_until, int(ram_mb), now, now, run_id]))


def drop_ram(run_id: str) -> None:
    """The run has no RAM ceiling after all: its RAM goes back to the budget."""
    get_store()._execute("UPDATE command_runs SET ram_mb = 0 WHERE run_id = ?", [run_id])


def running_count(host: str, line: str) -> int:
    """Running requests (processes) of the line on this host."""
    row = get_store()._fetch_one(
        "SELECT COUNT(*) AS n FROM command_runs WHERE status = 'running'"
        " AND host_node_key = ? AND cmd_line = ?", [host, line]) or {}
    return int(row.get("n") or 0)


def running_counts(host: str) -> dict[str, int]:
    rows = get_store()._fetch_all(
        "SELECT cmd_line, COUNT(*) AS n FROM command_runs WHERE status = 'running' AND host_node_key = ?"
        " GROUP BY cmd_line", [host]) or []
    return {row["cmd_line"]: int(row["n"] or 0) for row in rows}


def reserved_mb(host: str) -> int:
    """RAM the running rows of this host took from the budget."""
    row = get_store()._fetch_one(
        "SELECT COALESCE(SUM(ram_mb), 0) AS n FROM command_runs WHERE status = 'running' AND host_node_key = ?",
        [host]) or {}
    return int(row.get("n") or 0)


def renew(run_id: str, owner: str, lease_until: str) -> dict | None:
    """Renew the claim; returns ``{cancel_requested}`` or None when the claim is gone."""
    if not get_store()._execute_affected(
            "UPDATE command_runs SET lease_until = ? WHERE run_id = ? AND status = 'running' AND lease_owner = ?",
            [lease_until, run_id, owner]):
        return None
    row = get_store()._fetch_one("SELECT cancel_requested FROM command_runs WHERE run_id = ?", [run_id]) or {}
    return {"cancel_requested": bool(int(row.get("cancel_requested") or 0))}


def mark_spawn_started(run_id: str, owner: str, process_owner_kind: str, owner_marker: str) -> bool:
    """The spawn stamp, written right before the first process is made (fenced to the claim).
    False = the claim is gone: nothing may be spawned. A stamped row is never queued again."""
    now = now_iso()
    return bool(get_store()._execute_affected(
        "UPDATE command_runs SET process_owner_kind = ?, owner_marker = ?, spawn_started_at = ?, updated_at = ?"
        " WHERE run_id = ? AND status = 'running' AND lease_owner = ?",
        [process_owner_kind, owner_marker, now, now, run_id, owner]))


def record_process(run_id: str, owner: str, ownership: dict) -> bool:
    """Store what the spawn knows of its processes (each one right after it exists). Only the
    known fields are written, so a later stage never clears an earlier record."""
    fields = {key: ownership[key] for key in ("process_owner_kind", "supervisor_pid", "supervisor_start_identity",
                                              "target_pid", "target_start_identity")
              if ownership.get(key) is not None}
    if not fields:
        return True
    sets = ", ".join(f"{key} = ?" for key in fields)
    return bool(get_store()._execute_affected(
        f"UPDATE command_runs SET {sets}, updated_at = ? WHERE run_id = ? AND lease_owner = ? AND status = 'running'",
        [*fields.values(), now_iso(), run_id, owner]))


def note_recovery(run_id: str, owner: str | None, reason: str | None) -> None:
    """Why a lapsed run is still held (``owner_server_unproven``, ``tree_unproven``...)."""
    get_store()._execute(
        "UPDATE command_runs SET recovery_reason = ?, updated_at = ? WHERE run_id = ? AND status = 'running'"
        " AND lease_owner = ?", [reason, now_iso(), run_id, owner])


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
        "UPDATE command_runs SET status = ?, exit_code = ?, timed_out = ?, memory_exceeded = ?,"
        " stdout_tail = ?, stderr_tail = ?, error_code = ?, duration_ms = ?, stdout_raw_b64 = ?,"
        " stderr_raw_b64 = ?, lease_until = NULL, finished_at = ?,"
        " updated_at = ? WHERE run_id = ? AND status = 'running' AND lease_owner = ?",
        [status, exit_code, int(timed_out), int(memory_exceeded), _tail(stdout_tail), _tail(stderr_tail),
         error_code, None if duration_ms is None else int(duration_ms), _b64(stdout_raw), _b64(stderr_raw),
         now, now, run_id, owner])
    return get(run_id) if affected else None


def output_raw(run_id: str) -> tuple[bytes | None, bytes | None]:
    """``(stdout, stderr)`` of a finished run as the bytes the command wrote (each stream's last
    ``executor.OUTPUT_LINES`` lines). Not in ``_COLUMNS``: the rows the queue polls and lists stay small.
    None where the run kept none (no process, a recovered end, a row from before migration 232)."""
    row = get_store()._fetch_one(
        "SELECT stdout_raw_b64, stderr_raw_b64 FROM command_runs WHERE run_id = ?", [run_id]) or {}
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
        "UPDATE command_runs SET status = ?, error_code = ?,"
        " cancel_requested = CASE WHEN ? = 1 THEN 1 ELSE cancel_requested END,"
        " finished_at = ?, updated_at = ? WHERE run_id = ? AND status = 'queued'",
        [status, error_code, 1 if cancel else 0, now, now, run_id])
    return get(run_id) if affected else None


def request_cancel(run_id: str) -> bool:
    return bool(get_store()._execute_affected(
        "UPDATE command_runs SET cancel_requested = 1, updated_at = ? WHERE run_id = ? AND status = 'running'",
        [now_iso(), run_id]))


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
        "UPDATE command_runs SET status = 'cancelled', error_code = ?, cancel_requested = 1,"
        " lease_owner = ?, lease_until = NULL, ram_mb = 0, recovery_reason = 'force_ended_by_user',"
        " finished_at = ?, updated_at = ? WHERE run_id = ? AND status = 'running'",
        [error_code, FORCE_ENDED_PREFIX + claim_of(row.get("lease_owner")), now, now, run_id])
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
        lapsed = " AND lease_until < ?" if lapsed_only else ""
        if not get_store()._execute_affected(
                "UPDATE command_runs SET lease_owner = ?, updated_at = ? WHERE run_id = ? AND status = 'running'"
                " AND lease_owner = ?" + lapsed, [fenced, now, run_id, owner, *([now] if lapsed_only else [])]):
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
        "UPDATE command_runs SET status = 'queued', lease_owner = NULL, lease_until = NULL, ram_mb = 0,"
        " supervisor_pid = NULL, supervisor_start_identity = NULL, target_pid = NULL,"
        " target_start_identity = NULL, process_owner_kind = NULL, owner_marker = NULL, recovery_reason = NULL,"
        " started_at = NULL, requeue_count = requeue_count + 1, enqueued_at = ?, updated_at = ?"
        " WHERE run_id = ? AND status = 'running' AND lease_owner = ? AND spawn_started_at IS NULL"
        " AND cancel_requested = 0",
        [now, now, run_id, fenced])
    return get(run_id) if affected else None


def finish_recovered(run_id: str, fenced: str, interrupted_code: str, cancelled_code: str) -> dict | None:
    """End a recovered run: ``cancelled`` when a cancel was asked (read in the same statement, so a
    cancel that lands during recovery is not lost), else ``failed`` with ``interrupted_code``."""
    now = now_iso()
    affected = get_store()._execute_affected(
        "UPDATE command_runs SET"
        " status = CASE WHEN cancel_requested = 1 THEN 'cancelled' ELSE 'failed' END,"
        " error_code = CASE WHEN cancel_requested = 1 THEN ? ELSE ? END,"
        " lease_until = NULL, finished_at = ?, updated_at = ?"
        " WHERE run_id = ? AND status = 'running' AND lease_owner = ?",
        [cancelled_code, interrupted_code, now, now, run_id, fenced])
    return get(run_id) if affected else None


def lapsed(host: str) -> list[dict]:
    """Running rows of this host whose claim lapsed (their worker stopped renewing), fenced
    ones included (recovery not finished)."""
    rows = get_store()._fetch_all(
        f"SELECT {_COLUMNS} FROM command_runs WHERE status = 'running' AND host_node_key = ?"
        " AND lease_until < ?", [host, now_iso()]) or []
    return [_row(r) for r in rows]


def by_source(source_ref: str) -> list[dict]:
    """Queued and running rows of one ``source_ref`` (a card run's requests)."""
    rows = get_store()._fetch_all(
        f"SELECT {_COLUMNS} FROM command_runs WHERE source_ref = ? AND status IN ('queued', 'running')"
        " ORDER BY queue_order, run_id", [source_ref]) or []
    return [_row(r) for r in rows]


def open_requests(host: str) -> list[dict]:
    """Queued and running rows of this host, oldest first."""
    rows = get_store()._fetch_all(
        f"SELECT {_COLUMNS} FROM command_runs WHERE host_node_key = ? AND status IN ('queued', 'running')"
        " ORDER BY queue_order, run_id", [host]) or []
    return [_row(r) for r in rows]


def waiting_since(host: str, cutoff: str) -> list[dict]:
    rows = get_store()._fetch_all(
        f"SELECT {_COLUMNS} FROM command_runs WHERE status = 'queued' AND host_node_key = ?"
        " AND enqueued_at < ?", [host, cutoff]) or []
    return [_row(r) for r in rows]


def active(host: str, line: str, status: str, limit: int = LIST_LIMIT) -> list[dict]:
    """This host's oldest ``limit`` rows of one line in one state (the status lists). Read per
    line and state, so a long queue of one line never hides another line's rows."""
    sql = (f"SELECT {_COLUMNS} FROM command_runs WHERE status = ? AND cmd_line = ? AND host_node_key = ?"
           f" ORDER BY enqueued_at, queue_order, run_id LIMIT {max(0, int(limit))}")
    rows = get_store()._fetch_all(sql, [status, line, host]) or []
    return [_row(r) for r in rows]

