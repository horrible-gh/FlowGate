"""ai_invoke_runs CRUD.

One row = one finished AI-invoke hop, written exactly once at finalize (upsert on
run_id). Live runs never appear here; they
stay in server memory until they finish. Callers pass native Python
values for the array fields (reached_doc_ids / fallback_history / register_errors)
-- this module owns JSON (de)serialization and write-time value caps, so a read
returns the same shape or [] for a corrupt or legacy value.

(migration 086) adds the exit diagnostics the same way: the timeout kind,
its one-line human reading, the two output tails and the unfinished-source path list.
Before it, all four existed only on the in-memory run, so a restarted process could
not tell "worked and ran out of clock" from "hung" for the hop it just lost.
"""
from __future__ import annotations

import json
import time
from typing import Any, Collection, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, iso_days_ago, now_iso

_runs = tables.ai_invoke_runs.c
_p = tables.projects.c
_d = tables.documents.c

# Write-time caps (MySQL TEXT is 65,535 bytes; truncate rather than fail
# outright, and mark what was dropped instead of silently shrinking the history).
_REACHED_DOC_IDS_MAX_ITEMS = 200
_HISTORY_MAX_ITEMS = 20
_HISTORY_MAX_SERIALIZED_BYTES = 16384

# The write-side floor for the exit diagnostics. The tails arrive
# already cut to ai_invoke_service.OUTPUT_TAIL_BYTES and finalize already hands over at
# most 20 paths -- these are not a second, looser budget but the same one restated where
# the row is actually built, so no other caller can widen either of them.
_OUTPUT_TAIL_MAX_CHARS = 8192
_SOURCE_DIRTY_FILES_MAX_ITEMS = 20
# last_tool_error's own write-time cap, separate from
# _OUTPUT_TAIL_MAX_CHARS above -- that one keeps the END of a raw process tail, this one
# keeps the FRONT of an already-short human-readable summary (do not reuse the name).
_LAST_TOOL_ERROR_MAX_CHARS = 500

# (migration 105): the write-plan submission
# endpoint (git_service._submit_review_write_plan) already rejects a plan bigger
# than this many serialized bytes with 422 before it ever reaches here -- this is
# a second, storage-side floor (MySQL TEXT's 65,535-byte ceiling), not the primary
# limit. A plan this function is somehow handed oversized anyway is stored as
# NULL with a diagnostic key rather than silently truncated JSON no reader could
# parse back.
_WRITE_PLAN_MAX_SERIALIZED_BYTES = 65000

# No scheduler exists in this deployment, so retention is swept from the
# write path -- at most once a day, mirroring the _cleanup_retained_scratches(project_id)
# precedent.
_PURGE_INTERVAL_SEC = 24 * 60 * 60
_RETENTION_DAYS = 90
_PURGE_BATCH_LIMIT = 1000

# upsert() adds status, which is always 'finished'. run_id is its conflict key.
_BOUND_COLUMNS = (
    "run_id", "group_id", "project_id", "doc_ref", "mode",
    "requested_ai_group_id",
    "outcome", "docs_reached", "docs_target", "reached_doc_ids",
    "end_reason", "stop_code", "stop_reason", "resumable", "exit_code",
    "last_message", "last_message_excerpt",
    "provider_id", "provider_name", "selected_provider_source", "fallback_allowed",
    "attempt_no", "attempts_used", "attempts_max",
    "fallback_history", "register_errors", "tool_call_misses", "turn_limit_exhausted",
    "oracle_mismatch", "source_dirty", "scratch_retained", "hop_item_seq",
    "token_id", "issued_to", "started_at", "finished_at", "duration_ms",
    "timeout_sec", "deadline_at",
    # ── the earlier implementation items 3 and 5 (migration 080) ────────────────────────────
    # Who ran this hop, what the server handled instead, and whether the user's handoff note
    # actually made it into the prompt. The text is not stored — only kind, length and sha256.
    "worker_document_type",
    "continuation_instruction_mode_requested",
    "continuation_instruction_mode_normalized",
    "continuation_instruction_mode_fallback_applied",
    "auto_handled_item_seqs",
    "prompt_message_source",
    "prompt_common_default_applied",
    "prompt_user_message_length",
    "prompt_user_message_sha256",
    "prompt_final_length",
    "prompt_final_sha256",
    # -- the earlier implementation 2 (migration 086) --------------------------------------
    # Why this hop's clock ran out, said once for a machine (timeout_kind) and once for a
    # person (timeout_diagnosis), plus what the worker last printed and which files it left
    # behind. `timeout_kind` NULL on a timeout row is not "unknown kind" -- it means the
    # watchdog left no mark at all (a legacy row, or a plain communicate() expiry).
    "timeout_kind", "timeout_diagnosis", "stdout_tail", "stderr_tail",
    "source_dirty_files",
    # -- API provider diagnostics (migration 095) -----------------------------
    # API provider server-mediated self-HTTP diagnostics: which internal base a hop
    # used, its last mediated tool call's outcome, and its turn/model-call/tool-call
    # counters -- 095's ten, plus transport_fallback_kind (migration 101), which records
    # why that transport base was chosen. All eleven are read with
    # .get() at every write site, so a run with none of this (CLI, spawn failure, a row
    # from before the matching migration) stores NULL.
    "operator_api_base", "transport_api_base", "transport_fallback_kind",
    "last_tool_name", "last_tool_status", "last_tool_error",
    "api_turns_used", "model_http_calls", "model_last_http_status",
    "tool_calls_received", "tool_calls_executed", "api_turn_trace",
    # -- the earlier change the earlier implementation (migration 105) -----------------
    # The anchored write-plan engine's bound contract (the earlier implementation, Q&A on
    # ): a review-message write turn's policy (was it requested at all,
    # was test-path editing allowed) and the plan the worker-token submission
    # endpoint (`POST .../git/merge/{merge_id}/write-plan`) attaches before the
    # run exits. NULL on all three for every run that is not such a turn.
    "write_requested_by_human", "allow_test_edits", "write_plan_json",
    "created_at", "updated_at",
)

# (DB-1 W-15, migration 165): the run's invocation origin kind and its Graph ledger
# execution. Bound only when the row carries a value AND the column exists: before migration 165 an INSERT naming
# them would fail and the finished run's row would be lost, so a row without them writes exactly as before.
_LINK_COLUMNS = ("invocation_origin_kind", "graph_exec_id")

# (migration 193): how the browser picked a chat call's AI (user_pick / stored /
# last_answered / default_fallback). Bound like the link columns above: only when the row carries a value
# AND the column exists, so a server ahead of its migration still writes the finished run's row.
_CLIENT_ORIGIN_COLUMNS = ("client_provider_origin",)

# (migration 172): the remote Job identity of a remote CLI run (target /
# claiming Agent, job_id / attempt_id, states). Bound like the link columns above: only when
# the run used a remote connection AND the column exists.
_REMOTE_JOB_COLUMN = "remote_job_json"

_ARRAY_FIELDS = ("reached_doc_ids", "fallback_history", "register_errors",
                 "auto_handled_item_seqs", "source_dirty_files", "api_turn_trace")
_BOOL_FIELDS = ("resumable", "turn_limit_exhausted", "oracle_mismatch",
                "continuation_instruction_mode_fallback_applied",
                "prompt_common_default_applied", "fallback_allowed")
_NULLABLE_BOOL_FIELDS = ("source_dirty", "write_requested_by_human", "allow_test_edits")

_last_purge_mono: Optional[float] = None


def _dump_array(field: str, value: Any) -> Optional[str]:
    """Serialize an array field, applying its cap. None passes through."""
    if value is None:
        return None
    items = list(value)

    if field in ("reached_doc_ids", "auto_handled_item_seqs"):
        if len(items) > _REACHED_DOC_IDS_MAX_ITEMS:
            items = items[-_REACHED_DOC_IDS_MAX_ITEMS:]  # drop the oldest (head)
        return json.dumps(items, ensure_ascii=False)

    if field == "source_dirty_files":
        # Capped at the HEAD, unlike the two histories above: finalize sorts the spilled
        # paths and keeps the first 20, so the 20 a reader gets back have to be that same
        # first 20. Taking the tail here would answer a different question than the run did.
        return json.dumps(items[:_SOURCE_DIRTY_FILES_MAX_ITEMS], ensure_ascii=False)

    if field == "api_turn_trace":
        # The worker has already bounded this to its newest 20 complete turn entries.  Do
        # not apply the history byte cap below: its {reason: truncated} marker is not a
        # trace entry and would break consumers that read every entry's trace fields.
        return json.dumps(items[-20:], ensure_ascii=False)

    # fallback_history / register_errors: item cap, then byte cap, oldest dropped
    # first, with the drop count recorded at the head so a truncated history reads
    # as truncated instead of "that's all there ever was".
    dropped = max(0, len(items) - _HISTORY_MAX_ITEMS)
    if dropped:
        items = items[dropped:]
    while items and len(json.dumps(items, ensure_ascii=False).encode("utf-8")) > _HISTORY_MAX_SERIALIZED_BYTES:
        items.pop(0)
        dropped += 1
    if dropped:
        items = [{"reason": "truncated", "dropped": dropped}, *items]
    return json.dumps(items, ensure_ascii=False)


def _clip_tail(value: Any) -> Optional[str]:
    """Last `_OUTPUT_TAIL_MAX_CHARS` characters, or None. Never widens what it was given."""
    if value is None:
        return None
    return str(value)[-_OUTPUT_TAIL_MAX_CHARS:]


def _clip_reason(value: Any) -> Optional[str]:
    """First `_LAST_TOOL_ERROR_MAX_CHARS` characters of a diagnostic reason, or None.

    Deliberately its own constant, not `_OUTPUT_TAIL_MAX_CHARS`: a tool
    error is already a short human-readable summary from `_registration_error_summary`
    (itself capped at 500 chars), not a raw process tail worth keeping the END of.
    """
    if value is None:
        return None
    return str(value)[:_LAST_TOOL_ERROR_MAX_CHARS]


def _load_array(raw: Any) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _dump_write_plan(value: Any) -> Optional[str]:
    """Serialize the write-plan object field. None passes through; an
    already-oversized plan (the submission endpoint's own cap should have
    caught this first) is dropped rather than silently truncated -- a plan
    missing operations mid-JSON is worse than a plan missing entirely."""
    if value is None:
        return None
    encoded = json.dumps(value, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > _WRITE_PLAN_MAX_SERIALIZED_BYTES:
        return json.dumps({"error": "write_plan_too_large_to_persist"})
    return encoded


def _load_write_plan(raw: Any) -> Optional[dict]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _row_to_payload(row: dict) -> dict:
    payload = dict(row)
    for field in _ARRAY_FIELDS:
        payload[field] = _load_array(row.get(field))
    for field in _BOOL_FIELDS:
        payload[field] = bool(row.get(field))
    for field in _NULLABLE_BOOL_FIELDS:
        raw = row.get(field)
        payload[field] = None if raw is None else bool(raw)
    payload["write_plan"] = _load_write_plan(row.get("write_plan_json"))
    if _REMOTE_JOB_COLUMN in row:
        payload["remote_job"] = _load_write_plan(row.get(_REMOTE_JOB_COLUMN))
    return payload


def upsert(row: dict[str, Any]) -> None:
    """Persist a finished run -- one call per run_id, ever.

    `row` carries native values for the array fields; this function handles JSON
    encoding and the truncation rules. `created_at` is bound on INSERT
    only and left out of the DO UPDATE SET clause, so a repeat call (there should
    never be one) cannot move the row's original creation time.
    """
    values = {
        "run_id": row["run_id"],
        "group_id": row["group_id"],
        "project_id": row["project_id"],
        "requested_ai_group_id": row.get("requested_ai_group_id"),
        "doc_ref": row["doc_ref"],
        "mode": row["mode"],
        "outcome": row.get("outcome"),
        "docs_reached": row.get("docs_reached", 0),
        "docs_target": row.get("docs_target"),
        "reached_doc_ids": _dump_array("reached_doc_ids", row.get("reached_doc_ids")),
        "end_reason": row.get("end_reason"),
        "stop_code": row.get("stop_code"),
        "stop_reason": row.get("stop_reason"),
        "resumable": 1 if row.get("resumable") else 0,
        "exit_code": row.get("exit_code"),
        "last_message": row.get("last_message"),
        "last_message_excerpt": row.get("last_message_excerpt"),
        "provider_id": row.get("provider_id"),
        "provider_name": row.get("provider_name"),
        "selected_provider_source": row.get("selected_provider_source"),
        "fallback_allowed": 1 if row.get("fallback_allowed") else 0,
        "attempt_no": row.get("attempt_no", 0),
        "attempts_used": row.get("attempts_used", 0),
        "attempts_max": row.get("attempts_max"),
        "fallback_history": _dump_array("fallback_history", row.get("fallback_history")),
        "register_errors": _dump_array("register_errors", row.get("register_errors")),
        "tool_call_misses": row.get("tool_call_misses", 0),
        "turn_limit_exhausted": 1 if row.get("turn_limit_exhausted") else 0,
        "oracle_mismatch": 1 if row.get("oracle_mismatch") else 0,
        "source_dirty": (
            None if row.get("source_dirty") is None else (1 if row.get("source_dirty") else 0)
        ),
        "scratch_retained": row.get("scratch_retained"),
        "hop_item_seq": row.get("hop_item_seq"),
        "token_id": row.get("token_id"),
        "issued_to": row.get("issued_to"),
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "duration_ms": row.get("duration_ms"),
        "timeout_sec": row.get("timeout_sec"),
        "deadline_at": row.get("deadline_at"),
        # ── the earlier implementation items 3 and 5 (migration 080) ───────────────────────
        "worker_document_type": row.get("worker_document_type"),
        "continuation_instruction_mode_requested": row.get(
            "continuation_instruction_mode_requested"
        ),
        "continuation_instruction_mode_normalized": row.get(
            "continuation_instruction_mode_normalized"
        ),
        "continuation_instruction_mode_fallback_applied": (
            1 if row.get("continuation_instruction_mode_fallback_applied") else 0
        ),
        "auto_handled_item_seqs": _dump_array(
            "auto_handled_item_seqs", row.get("auto_handled_item_seqs")
        ),
        "prompt_message_source": row.get("prompt_message_source"),
        "prompt_common_default_applied": (
            1 if row.get("prompt_common_default_applied") else 0
        ),
        "prompt_user_message_length": int(row.get("prompt_user_message_length") or 0),
        "prompt_user_message_sha256": row.get("prompt_user_message_sha256"),
        "prompt_final_length": int(row.get("prompt_final_length") or 0),
        "prompt_final_sha256": row.get("prompt_final_sha256"),
        # -- the earlier implementation 3.2: every caller that has no diagnostics -- a spawn failure, an
        # API-mode run, the orphaned-lease record written from a bare lease row -- reaches
        # here through .get() and stores NULL. Absence is a value, and it must never be the
        # reason a finished hop fails to leave a row behind.
        "timeout_kind": row.get("timeout_kind"),
        "timeout_diagnosis": row.get("timeout_diagnosis"),
        "stdout_tail": _clip_tail(row.get("stdout_tail")),
        "stderr_tail": _clip_tail(row.get("stderr_tail")),
        "source_dirty_files": _dump_array("source_dirty_files", row.get("source_dirty_files")),
        # -- the earlier implementation ( 3.3): every caller reaches these through .get, so a
        # run with none of this diagnostic (CLI, spawn failure, orphaned-lease record)
        # stores NULL exactly like the 086c exit diagnostics above do.
        "operator_api_base": row.get("operator_api_base"),
        "transport_api_base": row.get("transport_api_base"),
        "transport_fallback_kind": row.get("transport_fallback_kind"),
        "last_tool_name": row.get("last_tool_name"),
        "last_tool_status": row.get("last_tool_status"),
        "last_tool_error": _clip_reason(row.get("last_tool_error")),
        "api_turns_used": row.get("api_turns_used"),
        "model_http_calls": row.get("model_http_calls"),
        "model_last_http_status": row.get("model_last_http_status"),
        "tool_calls_received": row.get("tool_calls_received"),
        "tool_calls_executed": row.get("tool_calls_executed"),
        "api_turn_trace": _dump_array("api_turn_trace", row.get("api_turn_trace")),
        # -- the earlier change the earlier implementation (migration 105) -------------
        "write_requested_by_human": (
            None if row.get("write_requested_by_human") is None
            else (1 if row.get("write_requested_by_human") else 0)
        ),
        "allow_test_edits": (
            None if row.get("allow_test_edits") is None
            else (1 if row.get("allow_test_edits") else 0)
        ),
        "write_plan_json": _dump_write_plan(row.get("write_plan")),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    store = get_store()
    links = tuple(col for col in (*_LINK_COLUMNS, *_CLIENT_ORIGIN_COLUMNS)
                  if row.get(col) is not None and store.column_exists("ai_invoke_runs", col))
    bound = (*_BOUND_COLUMNS, *links, "execution_nonce")
    values["execution_nonce"] = row.get("execution_nonce")
    values.update({col: row[col] for col in links})
    if isinstance(row.get("remote_job"), dict) and store.column_exists("ai_invoke_runs", _REMOTE_JOB_COLUMN):
        bound = (*bound, _REMOTE_JOB_COLUMN)
        values[_REMOTE_JOB_COLUMN] = json.dumps(row["remote_job"], ensure_ascii=False, sort_keys=True)
    from flowgate.ai.invoke.repository import ai_run_identity as identity
    with store.transaction():
        if row.get("execution_nonce"):
            identity.assert_owner(row, store=store)
        elif store._fetch_one(sa.select(tables.ai_run_owners.c.run_id)
                              .where(tables.ai_run_owners.c.run_id == row["run_id"])):
            raise identity.RunIdentityConflict()
        inserted = store.insert_isolated(
            sa.insert(tables.ai_invoke_runs).values({**{c: values[c] for c in bound}, "status": "finished"}),
            None, "ai_run_record_insert")
        if not inserted:
            # Legacy rows are readable, but no caller may adopt or overwrite them.
            if not row.get("execution_nonce"):
                raise identity.RunIdentityConflict()
            mutable = tuple(c for c in bound if c not in (
                "run_id", "created_at", *identity.IDENTITY_FIELDS))
            guard = ("run_id", *identity.IDENTITY_FIELDS)
            affected = store._execute_affected(
                sa.update(tables.ai_invoke_runs).where(*(_runs[c] == values[c] for c in guard))
                .values({c: values[c] for c in mutable}))
            if affected != 1:
                # MySQL may report zero for an identical, valid retry.
                existing = store._fetch_one(sa.select(tables.ai_invoke_runs).where(_runs.run_id == row["run_id"]))
                if affected != 0 or existing is None or any(existing.get(c) != values[c] for c in (*guard, *mutable)):
                    raise identity.RunIdentityConflict()


def max_serial_for_date(date_str: str) -> int:
    """Highest NNNNNN serial already used by a FINISHED run whose run_id starts with
    ``aiv_<date_str>_``.

    Paired with group_ai_leases.max_serial_for_date (which covers a run still open,
    with no row here yet) to floor the in-memory run-id counter after a restart --
    otherwise a fresh process reissues a serial an earlier process already used
    today, and upsert() being keyed on run_id means the earlier row is silently
    overwritten at the next finalize.
    """
    rows = get_store()._fetch_all(sa.select(_runs.run_id).where(_runs.run_id.like(f"aiv_{date_str}_%")))
    highest = 0
    for row in rows:
        try:
            highest = max(highest, int(str(row["run_id"]).rsplit("_", 1)[-1]))
        except (TypeError, ValueError):
            continue
    return highest


def set_write_plan(run_id: str, write_plan: dict) -> bool:
    """Attach a write plan to an ALREADY-PERSISTED row (the earlier change
    ). The ordinary path is the in-memory one (the run is still
    live when the worker submits): `ai_invoke.runtime.record_run_write_plan`
    sets it on the live run dict, and the next `upsert()` at finalize carries it
    over. This UPDATE-only fallback only matters for the race where the run
    already finished and its row is written by the time the submission arrives
    -- an `upsert()` here would be wrong (it has none of the run's other
    columns and would blow them all away with NULL). Returns whether a row was
    found to update."""
    row = get_store()._fetch_one(sa.select(_runs.run_id).where(_runs.run_id == run_id))
    if row is None:
        return False
    get_store()._execute(
        sa.update(tables.ai_invoke_runs).where(_runs.run_id == run_id)
        .values(write_plan_json=_dump_write_plan(write_plan), updated_at=now_iso()))
    return True


def get(run_id: str) -> Optional[dict]:
    """Detail lookup -- only consulted when the run is not in memory."""
    row = get_store()._fetch_one(sa.select(tables.ai_invoke_runs).where(_runs.run_id == run_id))
    return _row_to_payload(row) if row is not None else None


def latest_finished_for_group(group_id: str, doc_ref: Optional[str] = None) -> Optional[dict]:
    """The ONE most recent finished run of a group.

    Ordered exactly like :func:`list_by_group` -- newest `started_at`, then `run_id` as the
    tie-break -- and limited to one row on purpose. The caller (the rework prompt) asks
    "how did the run right before this one end?", so a row that is not the newest one must
    not be able to answer: searching backwards for an older timeout would hand a worker a
    handoff from a run that has already been superseded by a clean one.

    `doc_ref`, when given, additionally pins the row to the same document, so a group whose
    last run was on a different document does not leak that run's unfinished files here.
    """
    if doc_ref:
        row = get_store()._fetch_one(
            sa.select(tables.ai_invoke_runs).where(_runs.group_id == group_id, _runs.doc_ref == doc_ref)
            .order_by(_runs.started_at.desc(), _runs.run_id.desc()).limit(1))
    else:
        row = get_store()._fetch_one(
            sa.select(tables.ai_invoke_runs).where(_runs.group_id == group_id)
            .order_by(_runs.started_at.desc(), _runs.run_id.desc()).limit(1))
    return _row_to_payload(row) if row is not None else None


def list_history_page(group_id, project_id, doc_ref, before, limit):
    conditions = [_runs.group_id == group_id if group_id is not None else _runs.project_id == project_id]
    if doc_ref is not None:
        conditions.append(_runs.doc_ref == doc_ref)
    if before is not None:
        conditions.append(sa.or_(_runs.started_at < before[0],
                                 sa.and_(_runs.started_at == before[0], _runs.run_id < before[1])))
    rows = get_store()._fetch_all(
        sa.select(tables.ai_invoke_runs).where(*conditions)
        .order_by(_runs.started_at.desc(), _runs.run_id.desc()).limit(limit))
    return [_row_to_payload(row) for row in rows]


def list_by_group(group_id: str, limit: int) -> list[dict]:
    """Newest-first page for a group.

    The caller pads `limit` with the live-run count before merging with in-memory
    runs, so a page never shrinks just because some of its slots are still running.
    """
    rows = get_store()._fetch_all(
        sa.select(tables.ai_invoke_runs).where(_runs.group_id == group_id)
        .order_by(_runs.started_at.desc(), _runs.run_id.desc()).limit(limit))
    return [_row_to_payload(row) for row in rows]


def list_review_loops_by_user(user_id: str, limit: int = 100) -> list[dict]:
    """Restore a review-loop card only when it is the owner's latest run in its group.

    The newest run may be a non-review-loop run or a dismissed review-loop card.
    Both still supersede older cards; filtering dismissed rows before choosing the
    latest would resurrect an older card after [remove from list]. Run history stays
    untouched.
    """
    rows = get_store()._fetch_all(
        "SELECT r.* FROM ai_invoke_runs r "
        "INNER JOIN ai_invoke_document_review_loops l ON l.run_id = r.run_id "
        "WHERE r.issued_to = ? AND l.card_dismissed_at IS NULL "
        "AND NOT EXISTS ("
        "SELECT 1 FROM ai_invoke_runs newer "
        "WHERE newer.issued_to = r.issued_to AND newer.group_id = r.group_id "
        "AND (newer.started_at > r.started_at "
        "OR (newer.started_at = r.started_at AND newer.run_id > r.run_id))"
        ") "
        "ORDER BY r.started_at DESC, r.run_id DESC LIMIT ?",
        [user_id, limit],
    )
    return [_row_to_payload(row) for row in rows]


def list_by_project(project_id: str, limit: int) -> list[dict]:
    """Newest-first page for a project."""
    rows = get_store()._fetch_all(
        sa.select(tables.ai_invoke_runs).where(_runs.project_id == project_id)
        .order_by(_runs.started_at.desc(), _runs.run_id.desc()).limit(limit))
    return [_row_to_payload(row) for row in rows]


def list_finished_for_notifications(project_id: str, limit: int) -> tuple[list[dict], int]:
    """Finished-only project page for the notification AI section.

    This intentionally does not merge process memory: only durable rows with a
    completion timestamp belong in the completed-call history.
    """
    store = get_store()
    rows = store._fetch_all(
        store._sql("ai_invoke_runs.list_finished_for_notifications"),
        [project_id, limit],
    )
    count = store._fetch_one(
        store._sql("ai_invoke_runs.count_finished_for_notifications"),
        [project_id],
    )
    return [_row_to_payload(row) for row in rows], int(count["cnt"] if count else 0)


def list_finished_by_issuer_for_notifications(
    user_id: str, limit: int, readable: Optional[Collection[str]]
) -> tuple[list[dict], int]:
    """The newest finished runs ``user_id`` started, over every project, and how many there are.

    ``readable`` holds the projects the user may read (``rbac.access.member_projects``; None: every project), so a
    run of a project the user may no longer read is neither listed nor counted.
    """
    conditions = [sa.null() if user_id is None else _runs.issued_to == user_id, _runs.finished_at.is_not(None)]
    if readable is not None:
        conditions.append(_runs.project_id.in_(sorted(readable)) if readable else sa.null())
    store = get_store()
    rows = store._fetch_all(
        sa.select(tables.ai_invoke_runs, _d.title.label("doc_title"), _d.type_code.label("doc_type_code"),
                  _p.project_name)
        .select_from(tables.ai_invoke_runs).join(tables.projects, _p.project_id == _runs.project_id)
        .outerjoin(tables.documents, sa.and_(_d.doc_id == _runs.doc_ref, _d.project_id == _runs.project_id))
        .where(*conditions).order_by(_runs.finished_at.desc(), _runs.run_id.desc()).limit(limit))
    count = store._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.ai_invoke_runs)
        .join(tables.projects, _p.project_id == _runs.project_id)
        .outerjoin(tables.documents, sa.and_(_d.doc_id == _runs.doc_ref, _d.project_id == _runs.project_id))
        .where(*conditions))
    return [_row_to_payload(row) for row in rows], int(count["cnt"] if count else 0)


def count_by_group(group_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.ai_invoke_runs).where(_runs.group_id == group_id))
    return row["cnt"] if row else 0


def count_by_project(project_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.ai_invoke_runs).where(_runs.project_id == project_id))
    return row["cnt"] if row else 0


def purge_older_than(cutoff_iso: str, limit: int = _PURGE_BATCH_LIMIT) -> None:
    """Delete the oldest finished runs past `cutoff_iso`, capped at `limit` per call.

    The victim id list is wrapped in a derived table because MySQL refuses to
    reference the delete target directly inside its own subquery; SQLite and
    PostgreSQL tolerate the extra wrapping the same way.
    """
    get_store()._execute(
        "DELETE FROM ai_invoke_runs WHERE run_id IN ("
        "  SELECT run_id FROM ("
        "    SELECT run_id FROM ai_invoke_runs WHERE finished_at < ? "
        "    ORDER BY finished_at LIMIT ?"
        "  ) AS victims"
        ")",
        [cutoff_iso, limit],
    )


def maybe_purge() -> None:
    """Sweep rows past the 90-day retention window, at most once per 24h process-local
    (this deployment has no scheduler, so retention rides the write path).

    Call right after `upsert()`. Exceptions are swallowed: a failed sweep must never
    affect the save that triggered it.
    """
    global _last_purge_mono
    now_mono = time.monotonic()
    if _last_purge_mono is not None and (now_mono - _last_purge_mono) < _PURGE_INTERVAL_SEC:
        return
    _last_purge_mono = now_mono
    try:
        purge_older_than(iso_days_ago(_RETENTION_DAYS))
    except Exception:
        pass
