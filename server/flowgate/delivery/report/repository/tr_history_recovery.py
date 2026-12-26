"""Durable journal for non-atomic TR/Time-Machine reapply recovery (0648)."""
from __future__ import annotations

import uuid

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.tr_history_recovery.c

_UNRESOLVED = ("prepared", "git_applied", "recovery_required")
_PHASES = frozenset((*_UNRESOLVED, "resolved"))
_RESOLUTIONS = frozenset(("ledger_completed", "compensated"))


def by_recovery_id(recovery_id: str) -> dict | None:
    return get_store()._fetch_one(
        sa.select(tables.tr_history_recovery).where(_r.recovery_id == recovery_id)
    )


def create_prepared(
    *, project_id: str, group_id: str, doc_id: str,
    source_ledger_row_id: int, pre_git_head_sha: str,
) -> dict:
    recovery_id = uuid.uuid4().hex
    now = now_iso()
    get_store()._execute(sa.insert(tables.tr_history_recovery).values(
        recovery_id=recovery_id, project_id=project_id, group_id=group_id, doc_id=doc_id,
        operation='reapply', source_ledger_row_id=int(source_ledger_row_id), phase='prepared',
        pre_git_head_sha=pre_git_head_sha, created_at=now, updated_at=now))
    row = by_recovery_id(recovery_id)
    if row is None:
        raise RuntimeError("reapply recovery journal insert was not durable")
    return row


def mark_git_applied(recovery_id: str, git_commit_sha: str) -> dict:
    now = now_iso()
    get_store()._execute(
        sa.update(tables.tr_history_recovery)
        .where(_r.recovery_id == recovery_id, _r.phase == 'prepared')
        .values(phase='git_applied', git_commit_sha=git_commit_sha, error_detail=None, updated_at=now)
    )
    row = by_recovery_id(recovery_id)
    if row is None or row.get("phase") != "git_applied" or row.get("git_commit_sha") != git_commit_sha:
        raise RuntimeError("reapply recovery journal did not enter git_applied")
    return row


def mark_recovery_required(recovery_id: str, error_detail: str) -> dict:
    now = now_iso()
    get_store()._execute(
        sa.update(tables.tr_history_recovery)
        .where(_r.recovery_id == recovery_id, _r.phase != 'resolved')
        .values(phase='recovery_required', error_detail=str(error_detail)[-4000:], updated_at=now)
    )
    row = by_recovery_id(recovery_id)
    if row is None:
        raise RuntimeError("reapply recovery journal disappeared")
    return row


def resolve(
    recovery_id: str, *, resolution: str | None, error_detail: str | None = None,
) -> dict:
    if resolution is not None and resolution not in _RESOLUTIONS:
        raise ValueError(resolution)
    now = now_iso()
    get_store()._execute(
        sa.update(tables.tr_history_recovery)
        .where(_r.recovery_id == recovery_id, _r.phase != 'resolved')
        .values(phase='resolved', resolution=resolution,
                error_detail=str(error_detail)[-4000:] if error_detail else None, updated_at=now)
    )
    row = by_recovery_id(recovery_id)
    if row is None or row.get("phase") != "resolved":
        raise RuntimeError("reapply recovery journal did not resolve")
    return row


def unresolved_by_group(group_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.tr_history_recovery)
        .where(_r.group_id == group_id, _r.phase.in_(_UNRESOLVED))
        .order_by(_r.id)
    )


def has_unresolved(group_id: str) -> bool:
    row = get_store()._fetch_one(
        sa.select(_r.id)
        .where(_r.group_id == group_id, _r.phase.in_(_UNRESOLVED))
        .order_by(_r.id).limit(1)
    )
    return row is not None
