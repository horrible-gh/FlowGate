"""Git integration storage (, migration 056).

project_git_config / group_git_state / git_merge_session(+_file) CRUD.

Secret handling invariant (DB0007 I5): ``secret_enc`` only ever receives values
produced by git_service.encrypt_secret() — this module stores what it is given
and never logs it.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import meta_cache, tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.gate.repository.git_sessions import (  # noqa: F401 (re-exported)
    ACTION_VALUES, SESSION_KIND_MERGE, SESSION_KIND_TR_REVERT, SESSION_KIND_TR_REAPPLY,
    SESSION_KIND_GROUP_UPDATE, SESSION_KIND_BRANCH_MERGE, SESSION_KIND_GRAPH_ATTEMPT_MERGE, SESSION_KINDS,
    TR_SESSION_KINDS, WORKTREE_SESSION_KINDS, MERGE_REVIEW_SESSION_KINDS, OWNER_GROUP, OWNER_BRANCH_MERGE,
    session_kind, session_owner_type, is_branch_merge_session, session_project_id, session_context,
    create_session, create_branch_merge_session, list_branch_merge_sessions, add_session_files,
    replace_session_files, get_session, get_open_session_by_group, session_files, mark_file_resolved,
    CHECKPOINT_STATES, create_resolution_checkpoint, rollback_resolution_checkpoint, get_resolution_checkpoint,
    _decode_resolution_checkpoint, active_resolution_checkpoint, set_resolution_checkpoint_replay,
    invalidate_resolution_checkpoint, invalidate_resolution_checkpoint_for_merge, consume_resolution_checkpoint,
    consume_active_resolution_checkpoint, remaining_conflicts,
)

_log = logging.getLogger(__name__)

_config = tables.project_git_config.c
_state = tables.group_git_state.c
_session = tables.git_merge_session.c
_group = tables.groups.c

PROVIDER_VALUES = ("github", "gitlab", "gitea", "gitbucket", "generic")
STATE_VALUES = (
    "none", "awaiting_choice", "merging", "conflict", "merged", "pushed", "waiting",
)
# TR work-scope check enforcement stages (migration 071). The order IS the
# strength, and tr_scope_service uses it for the "observe < warn < enforce" comparison.
TR_SCOPE_STAGE_VALUES = ("observe", "warn", "enforce")


# ── project_git_config ────────────────────────────────────────────────────────

def _get_config_db(project_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.project_git_config).where(_config.project_id == project_id)
    )


def get_config(project_id: str) -> Optional[dict]:
    """TTL-cached read — several layers each re-fetch the
    config on one screen load. Returns a copy so a caller mutating its row
    cannot poison the cache; upsert/delete below invalidate explicitly (they
    also read via _get_config_db so their existence checks are never stale)."""
    row = meta_cache.git_config_cache().get_or_load(
        project_id, lambda: _get_config_db(project_id)
    )
    return dict(row) if isinstance(row, dict) else row


def upsert_config(project_id: str, data: dict[str, Any]) -> dict:
    """Insert or update the project's git config.

    ``data['secret_enc']`` semantics: the key must always be present and carry
    the FINAL value to store (the caller resolves the null=keep / ""=clear /
    value=replace protocol before reaching storage).
    """
    now = now_iso()
    existing = _get_config_db(project_id)
    store = get_store()
    if existing is None:
        store._execute(
            sa.insert(tables.project_git_config).values(
                project_id=project_id, repo_url=data["repo_url"], provider=data.get("provider") or "generic",
                username=data.get("username"), secret_enc=data.get("secret_enc"),
                base_branch=data.get("base_branch") or "main",
                default_finalize_action=data.get("default_finalize_action") or "wait",
                enabled=1 if data.get("enabled") else 0, translate_url=data.get("translate_url"),
                author_name=data.get("author_name"), author_email=data.get("author_email"),
                tr_scope_stage=data.get("tr_scope_stage") or "observe", created_at=now, updated_at=now)
        )
    else:
        store._execute(
            sa.update(tables.project_git_config).where(_config.project_id == project_id).values(
                repo_url=data["repo_url"], provider=data.get("provider") or "generic",
                username=data.get("username"), secret_enc=data.get("secret_enc"),
                base_branch=data.get("base_branch") or "main",
                default_finalize_action=data.get("default_finalize_action") or "wait",
                enabled=1 if data.get("enabled") else 0, translate_url=data.get("translate_url"),
                author_name=data.get("author_name"), author_email=data.get("author_email"),
                tr_scope_stage=data.get("tr_scope_stage") or "observe", updated_at=now)
        )
    meta_cache.invalidate_git_config(project_id)
    return get_config(project_id)  # type: ignore[return-value]


def set_default_merge_target(project_id: str, branch: Optional[str]) -> None:
    """Persist the project's suggested finalize target without
    disturbing any other git config field. A non-base integration branch that a
    finalize actually merged into becomes this project's suggested default for
    the NEXT group's finalize dialog, instead of resetting to base_branch every
    time. ``None``/blank clears the suggestion back to "none"."""
    if _get_config_db(project_id) is None:
        return
    get_store()._execute(
        sa.update(tables.project_git_config).where(_config.project_id == project_id)
        .values(default_merge_target=branch or None)
    )
    meta_cache.invalidate_git_config(project_id)


def delete_config(project_id: str) -> bool:
    if _get_config_db(project_id) is None:
        return False
    get_store()._execute(
        sa.delete(tables.project_git_config).where(_config.project_id == project_id)
    )
    meta_cache.invalidate_git_config(project_id)
    return True


# ── group_git_state ───────────────────────────────────────────────────────────

def get_state(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.group_git_state).where(_state.group_id == group_id)
    )


def get_state_by_branch(project_id: str, branch: str) -> Optional[dict]:
    """Return any durable FlowGate owner of a group worktree branch.

    Unlike ``list_states_of_project``, this intentionally includes unregistered
    historical/failure rows: a stale internal branch must never become another
    group's work base merely because its worktree is currently absent.
    """
    return get_store()._fetch_one(
        sa.select(tables.group_git_state).where(_state.project_id == project_id, _state.branch == branch)
    )


def register_worktree(group_id: str, project_id: str, branch: str) -> dict:
    """Record a group's worktree in the ledger (idempotent upsert)."""
    now = now_iso()
    store = get_store()
    existing = get_state(group_id)
    if existing is None:
        store._execute(
            sa.insert(tables.group_git_state).values(
                group_id=group_id, project_id=project_id, branch=branch, worktree_registered=1, status="none",
                created_at=now, updated_at=now)
        )
    else:
        store._execute(
            sa.update(tables.group_git_state).where(_state.group_id == group_id)
            .values(branch=branch, worktree_registered=1, updated_at=now)
        )
    return get_state(group_id)  # type: ignore[return-value]


def unregister_worktree(group_id: str) -> None:
    """Drop the worktree registration after slot cleanup (the earlier change
    ). status / merge_commit remain untouched as group history; the row
    simply stops counting as an active slot (list_states_of_project filters on
    worktree_registered = 1)."""
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(worktree_registered=0, updated_at=now_iso())
    )


def set_initial_source_sync(group_id: str, sha: Optional[str]) -> None:
    """Persist the earlier change the earlier implementation initial-source-sync marker.

    Called exactly once per group, inside the project git lock, right after the
    ONE forced reset+clean lands (or, for a legacy group with prior
    tr_commit_ledger history, as a safe non-destructive backfill — see
    git_service.ensure_initial_group_source_sync). No CAS/rowcount check: the
    caller already re-read the row inside the same lock immediately before
    calling this (marker recheck), so a second writer cannot be racing it.
    """
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(initial_source_sync_at=now_iso(), initial_source_sync_sha=sha, updated_at=now_iso())
    )


# ── group work-base commit record (migration 129) ──

WORK_BASE_VERIFIED = "verified"
WORK_BASE_UNVERIFIED = "unverified"
WORK_BASE_CONFIRMED = "confirmed"
WORK_BASE_STATES = (WORK_BASE_VERIFIED, WORK_BASE_UNVERIFIED, WORK_BASE_CONFIRMED)
WORK_BASE_LOG_KINDS = ("fork", "reopen_fork", "update", "backfill", "manual_confirm", "rewind")


def work_base_evidence(state: Optional[dict]) -> dict:
    """Decoded ``work_base_evidence`` JSON; ``{}`` for NULL or an unreadable value."""
    raw = (state or {}).get("work_base_evidence")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def set_work_base_record(
    group_id: str,
    *,
    work_base_sha: Optional[str],
    work_base_sync_sha: Optional[str],
    state: str,
    evidence: dict,
) -> None:
    """Replace the whole recorded floor of one group (fork, reopen, backfill, confirm)."""
    if state not in WORK_BASE_STATES:
        raise ValueError(f"invalid work base state: {state!r}")
    now = now_iso()
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id).values(
            work_base_sha=work_base_sha, work_base_sync_sha=work_base_sync_sha, work_base_state=state,
            work_base_evidence=json.dumps(evidence, ensure_ascii=False, sort_keys=True),
            work_base_recorded_at=now, updated_at=now)
    )


def record_legacy_work_base_if_missing(
    group_id: str, project_id: str, *, work_base_ref: str, work_base_sha: str,
    evidence: dict,
) -> bool:
    """Atomically pin a legacy base, record a verified floor, and audit it once.

    A conditional state update makes concurrent resolver calls idempotent. A
    different base pin means the classification is stale and must not be saved.
    """
    from flowgate.workspace.project.repository import groups as db_groups

    store = get_store()
    with store.transaction():
        row = get_state(group_id) or {}
        if row.get("work_base_state") is not None:
            return False
        group = db_groups.get_by_id(group_id) or {}
        if group.get("project_id") != project_id:
            raise ValueError("group project changed during work-base recovery")
        stored_ref = (group.get("work_base_ref") or "").strip()
        if stored_ref and stored_ref != work_base_ref:
            raise ValueError("group work-base ref changed during recovery")
        if not stored_ref:
            pinned = store._execute_affected(
                sa.update(tables.groups).where(_group.group_id == group_id, _group.work_base_ref.is_(None))
                .values(work_base_ref=work_base_ref, updated_at=now_iso())
            )
            if pinned != 1:
                return False  # another request pinned it; re-read its record
        now = now_iso()
        recorded = store._execute_affected(
            sa.update(tables.group_git_state).where(_state.group_id == group_id, _state.work_base_state.is_(None))
            .values(work_base_sha=work_base_sha, work_base_sync_sha=None, work_base_state="verified",
                    work_base_evidence=json.dumps(evidence, ensure_ascii=False, sort_keys=True),
                    work_base_recorded_at=now, updated_at=now)
        )
        if recorded != 1:
            return False
        append_work_base_log(
            group_id, project_id, "backfill", source_sha=work_base_sha,
            evidence={"state": "verified", "origin": evidence.get("origin")},
        )
    return True


def set_work_base_sync(group_id: str, sync_sha: str, expected_floor: Optional[str]) -> bool:
    """Advance ``work_base_sync_sha`` after a completed update-from-base.

    Conditional on the floor the caller validated, so a concurrent confirm or
    reopen cannot be overwritten with a value derived from a stale floor. The
    caller holds the project Git lock (every floor writer does), so reading the
    row back is an exact answer to "did the expected row move".
    """
    now = now_iso()
    floor = expected_floor or ""
    get_store()._execute(
        sa.update(tables.group_git_state)
        .where(_state.group_id == group_id,
               sa.func.coalesce(_state.work_base_sync_sha, _state.work_base_sha, "") == floor)
        .values(work_base_sync_sha=sync_sha, work_base_recorded_at=now, updated_at=now)
    )
    row = get_state(group_id) or {}
    return row.get("work_base_sync_sha") == sync_sha


def advance_work_base_sync(
    group_id: str,
    project_id: str,
    sync_sha: str,
    expected_floor: Optional[str],
    *,
    source_ref: Optional[str] = None,
    result_head: Optional[str] = None,
    merge_id: Optional[int] = None,
    evidence: Optional[dict] = None,
) -> bool:
    """Advance the floor and append its ``update`` audit row as ONE record.

    Returns False (nothing written) when the compare-and-set lost. When anything
    fails after the floor moved -- the audit insert included -- the previous floor
    is kept: the transaction rolls back, and because some adapters commit per
    statement the previous value is also restored explicitly (only while the row
    still holds ``sync_sha``) before the error propagates. The caller then rolls
    the Git merge back, so the floor never names a commit HEAD does not contain.
    """
    previous = get_state(group_id) or {}
    advanced = False
    try:
        with get_store().transaction():
            if not set_work_base_sync(group_id, sync_sha, expected_floor):
                return False
            advanced = True
            append_work_base_log(
                group_id, project_id, "update", source_ref=source_ref, source_sha=sync_sha,
                result_head=result_head, merge_id=merge_id, evidence=evidence,
            )
    except BaseException:
        if advanced:
            _restore_work_base_sync(group_id, sync_sha, previous)
        raise
    return True


def rewind_work_base_sync(
    group_id: str, project_id: str, sync_sha: Optional[str], expected_floor: str, *,
    result_head: str, actor: Optional[str] = None, evidence: Optional[dict] = None,
) -> bool:
    """Take the floor back after the update that set it was taken out of the branch, with its ``rewind`` audit row.

    ``sync_sha`` None: no update is left, the floor is ``work_base_sha`` again. Joins the caller's transaction, which
    has to roll back on False (nothing written: the floor is not ``expected_floor`` any more) as on an error.
    """
    now = now_iso()
    moved = get_store()._execute_affected(
        sa.update(tables.group_git_state)
        .where(_state.group_id == group_id, _state.work_base_sync_sha == expected_floor)
        .values(work_base_sync_sha=sync_sha, work_base_recorded_at=now, updated_at=now)
    )
    if moved != 1:
        return False
    append_work_base_log(
        group_id, project_id, "rewind", source_sha=sync_sha or (get_state(group_id) or {}).get("work_base_sha"),
        result_head=result_head, actor=actor, evidence=evidence,
    )
    return True


def _restore_work_base_sync(group_id: str, written_sha: str, previous: dict) -> None:
    try:
        # A missing value matches no row; ``== None`` would match a stored NULL.
        held = sa.null() if written_sha is None else _state.work_base_sync_sha == written_sha
        get_store()._execute(
            sa.update(tables.group_git_state).where(_state.group_id == group_id, held)
            .values(work_base_sync_sha=previous.get("work_base_sync_sha"),
                    work_base_recorded_at=previous.get("work_base_recorded_at"), updated_at=now_iso())
        )
    except Exception:  # noqa: BLE001 -- the original failure is what propagates
        import logging
        logging.getLogger(__name__).error(
            "work base floor restore failed for %s", group_id, exc_info=True)


def append_work_base_log(
    group_id: str,
    project_id: str,
    kind: str,
    *,
    source_ref: Optional[str] = None,
    source_sha: Optional[str] = None,
    result_head: Optional[str] = None,
    merge_id: Optional[int] = None,
    actor: Optional[str] = None,
    evidence: Optional[dict] = None,
) -> str:
    if kind not in WORK_BASE_LOG_KINDS:
        raise ValueError(f"invalid work base log kind: {kind!r}")
    import uuid

    log_id = uuid.uuid4().hex
    get_store()._execute(
        sa.insert(tables.group_work_base_sync_log).values(
            log_id=log_id, group_id=group_id, project_id=project_id, kind=kind, source_ref=source_ref,
            source_sha=source_sha, result_head=result_head, merge_id=merge_id, actor=actor,
            evidence=json.dumps(evidence, ensure_ascii=False, sort_keys=True) if evidence else None,
            created_at=now_iso())
    )
    return log_id


def list_work_base_log(group_id: str) -> list[dict]:
    log = tables.group_work_base_sync_log.c
    return get_store()._fetch_all(
        sa.select(tables.group_work_base_sync_log).where(log.group_id == group_id)
        .order_by(log.created_at, log.log_id)
    )


def set_status(
    group_id: str,
    status: str,
    *,
    merge_id: Optional[int] = None,
    merge_commit: Optional[str] = None,
) -> None:
    if status not in STATE_VALUES:
        raise ValueError(f"invalid git state: {status!r}")
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(status=status, merge_id=merge_id, merge_commit=merge_commit, updated_at=now_iso())
    )


def final_approval_retry_context(state: Optional[dict]) -> Optional[dict]:
    """Decode the durable clean-finalize retry snapshot (0555 A11).

    Invalid or legacy values fail closed: callers see no retry capability and
    therefore cannot approve an AC by guessing from terminal Git state alone.
    """
    raw = (state or {}).get("final_approval_retry")
    if not raw:
        return None
    if isinstance(raw, dict):
        parsed = raw
    else:
        try:
            parsed = json.loads(raw)
        except Exception:
            return None
    intent = parsed.get("intent") if isinstance(parsed, dict) else None
    if not isinstance(intent, dict) or not intent.get("approval_intent_id"):
        return None
    return parsed


def set_final_approval_retry(group_id: str, retry: dict) -> None:
    """Persist a retry snapshot without changing the ledger status.

    Used by the no-work/discarded terminal result, whose public label is not a
    value accepted by group_git_state.status.
    """
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(final_approval_retry=json.dumps(retry, ensure_ascii=False), updated_at=now_iso())
    )


def set_status_with_final_approval_retry(
    group_id: str,
    status: str,
    retry: dict,
    *,
    merge_id: Optional[int] = None,
    merge_commit: Optional[str] = None,
) -> None:
    """Record terminal Git and its approval retry evidence in one DB write."""
    if status not in STATE_VALUES:
        raise ValueError(f"invalid git state: {status!r}")
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(status=status, merge_id=merge_id, merge_commit=merge_commit,
                final_approval_retry=json.dumps(retry, ensure_ascii=False), updated_at=now_iso())
    )


def consume_final_approval_retry(group_id: str, approval_intent_id: str) -> bool:
    """CAS-clear exactly one retry snapshot inside the caller's transaction."""
    state = get_state(group_id)
    retry = final_approval_retry_context(state)
    intent = (retry or {}).get("intent") or {}
    if intent.get("approval_intent_id") != approval_intent_id:
        return False
    raw = (state or {}).get("final_approval_retry")
    # A missing value matches no row; ``== None`` would match a stored NULL.
    held = sa.null() if raw is None else _state.final_approval_retry == raw
    affected = get_store()._execute_affected(
        sa.update(tables.group_git_state).where(_state.group_id == group_id, held)
        .values(final_approval_retry=None, updated_at=now_iso())
    )
    return affected == 1


def list_states_by_status(statuses: list[str]) -> list[dict]:
    if not statuses:
        return []
    return get_store()._fetch_all(
        sa.select(tables.group_git_state).where(_state.status.in_(list(statuses)))
    )


def list_states_of_project(project_id: str) -> list[dict]:
    """Registered worktree ledger rows for one project.

    Scoped by project_id (``list_states_by_status`` spans every project and is
    unsuitable for per-project aggregation / pending_count). Covered by
    idx_group_git_state_project(project_id, status) — no schema change (DB0005).
    """
    return get_store()._fetch_all(
        sa.select(tables.group_git_state)
        .where(_state.project_id == project_id, _state.worktree_registered == 1)
    )


# ── git_merge_session (+ files) ───────────────────────────────────────────────

# one notice for every session close (a commit, an abort, the TTL sweep, an orphan close,
# a finalize / branch merge / group update end), after the row is written. A listener never fails the close.
_close_listeners: list = []


def on_session_closed(callback) -> None:
    """``callback(merge_id, status)`` after each ``close_session``."""
    _close_listeners.append(callback)


# Guards run BEFORE each session-row
# write (context, context CAS, close). The merge session claim registers one: a session an
# automatic pass processes under its claim is written only while that claim is still valid
# in the DB; a guard that raises stops the write. No guard registered → no change.
_write_guards: list = []


def _callback_name(callback) -> tuple:
    """Module and qualified name; None for one the callback does not have."""
    try:
        module = callback.__module__
    except AttributeError:
        module = None
    try:
        name = callback.__qualname__
    except AttributeError:
        name = None
    return module, name


def on_session_write(callback) -> None:
    """``callback(merge_id, operation)`` before each session-row write; raising refuses it.
    A callback with the same module/qualified name replaces the earlier one (reload-safe)."""
    key = _callback_name(callback)
    _write_guards[:] = [c for c in _write_guards if _callback_name(c) != key]
    _write_guards.append(callback)


def _guard_session_write(merge_id, operation: str) -> None:
    for callback in list(_write_guards):
        callback(merge_id, operation)


def close_session(merge_id: int, status: str) -> None:
    if status not in ("done", "aborted"):
        raise ValueError(f"invalid session close status: {status!r}")
    _guard_session_write(merge_id, "close")
    get_store()._execute(
        sa.update(tables.git_merge_session).where(_session.merge_id == merge_id)
        .values(status=status, closed_at=now_iso())
    )
    for callback in list(_close_listeners):
        try:
            callback(merge_id, status)
        except Exception:
            _log.warning("session close listener failed for merge %s", merge_id, exc_info=True)


def sessions_by_group(group_id: str) -> list[dict]:
    """Every session ever opened for a group, newest first.

    The open-session accessors above answer "what is this group doing now".  A
    deferred final approval also has to find the session it was parked on AFTER
    that session closed (re-approval), so the closed rows have to
    be reachable too.
    """
    # A missing value matches no row; ``== None`` would match the sessions without a group.
    owned = sa.null() if group_id is None else _session.group_id == group_id
    return get_store()._fetch_all(
        sa.select(tables.git_merge_session).where(owned).order_by(_session.merge_id.desc())
    )


def cas_session_context(merge_id: int, expected_raw: Any, context: dict) -> bool:
    """Replace a session's `context` only if the stored text is still `expected_raw`.

    :func:`set_session_context` is a blind write and `_execute` reports no rowcount
    (see [[store-execute-has-no-rowcount]]).  A final approval consuming its intent
    has to know whether THIS call was the one that consumed it, so it goes through
    the affected-row boundary with the previous text as the CAS condition.  Run
    inside a transaction the caller owns and the consume shares that unit of work.
    """
    _guard_session_write(merge_id, "cas_context")
    # A missing value matches no row; ``== None`` would match a stored NULL.
    held = sa.null() if expected_raw is None else _session.context == expected_raw
    affected = get_store()._execute_affected(
        sa.update(tables.git_merge_session).where(_session.merge_id == merge_id, held)
        .values(context=json.dumps(context or {}, ensure_ascii=False))
    )
    return affected == 1


def set_session_context(merge_id: int, context: dict) -> None:
    """Replace a session's `context` JSON (088).

    Read-modify-write is the caller's job. `_execute` reports no rowcount
    (see [[store-execute-has-no-rowcount]]), so a caller that has to know the write landed
    reads the row back instead of trusting a return value that does not exist.
    """
    _guard_session_write(merge_id, "set_context")
    get_store()._execute(
        sa.update(tables.git_merge_session).where(_session.merge_id == merge_id)
        .values(context=json.dumps(context or {}, ensure_ascii=False))
    )


def list_open_sessions() -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.git_merge_session).where(_session.status == "open")
    )


def touch_session(merge_id: int) -> None:
    """Bump a session's activity timestamp — the sweep TTL basis (0205 L §1).

    Called on session creation (via create_session's touched_at), resolve submission
    and a review conversation turn. Reads (the conflict list, the review screen) never
    call it (the earlier change the earlier implementation task 4(c)). A quiet session (no touch for the TTL window)
    is what the auto-recovery sweep reclaims."""
    get_store()._execute(
        sa.update(tables.git_merge_session).where(_session.merge_id == merge_id).values(touched_at=now_iso())
    )


# ── group_git_state provisioning-failure ledger (0205 L §2.4 / DB0005) ────────

def upsert_provision_failure(
    group_id: str, project_id: str, branch: str, error: str
) -> None:
    """Persist a worktree provisioning failure so it survives the one-shot SSE
    (0205 P scenario 4). Creates a minimal ledger row (worktree_registered=0,
    status='none') when the group has none yet, else records the error on the
    existing row. ``provision_error`` / ``provision_failed_at`` are always written
    as a pair. ``branch`` may be "" when the failure preceded branch-name
    resolution (E9) — the column is NOT NULL, so an empty string is stored."""
    now = now_iso()
    store = get_store()
    with store.transaction():
        existing = get_state(group_id)
        if existing is None:
            store._execute(
                sa.insert(tables.group_git_state).values(
                    group_id=group_id, project_id=project_id, branch=branch or "", worktree_registered=0,
                    status="none", provision_error=error, provision_failed_at=now, created_at=now, updated_at=now)
            )
        else:
            store._execute(
                sa.update(tables.group_git_state).where(_state.group_id == group_id)
                .values(provision_error=error, provision_failed_at=now, updated_at=now)
            )


def clear_provision_failure(group_id: str) -> None:
    """Clear the provisioning-failure marker after a successful provision (0205
    L §2.4). No-op when the group has no row. Cleared as a pair."""
    get_store()._execute(
        sa.update(tables.group_git_state).where(_state.group_id == group_id)
        .values(provision_error=None, provision_failed_at=None, updated_at=now_iso())
    )


def list_states_of_project_any(project_id: str) -> list[dict]:
    """Every ledger row for a project, registered or not (0205 L §2.8).

    ``list_states_of_project`` filters worktree_registered=1; the provision-failure
    surface needs the UNregistered failure rows too. Covered by
    idx_group_git_state_project(project_id, status) left prefix (DB0005 §4)."""
    return get_store()._fetch_all(
        sa.select(tables.group_git_state).where(_state.project_id == project_id)
    )
