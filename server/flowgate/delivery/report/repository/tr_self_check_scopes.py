"""Effective progress of Self-check runs and the owner scopes of managed provider runs: the
progress rows, the registration and closing of a scope, and the runs a closed scope cancels.

Split out of ``tr_self_check_runs.py``, which imports every name here back, so
``flowgate.delivery.report.repository.tr_self_check_runs`` still exports them. This module must
not import ``tr_self_check_runs``.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.report.repository.tr_self_check_rows import (
    _equals, _lock_host_capacity, _normalize_row, _progress_stamp,
)

_r = tables.tr_self_check_runs.c
_p = tables.tr_self_check_run_progress.c
_s = tables.tr_self_check_owner_scopes.c


# immutable parent scope is written in create_pending's transaction. Reads do
# not join tokens/documents, so consuming a token or linking a draft cannot replay it.
_PROGRESS_RANK = {"queued": 0, "pending": 0, "running": 1, "completed": 2, "failed": 2, "cancelled": 2}


def record_effective_progress(run_id: str, *, status: str | None = None,
                              output_bytes: int | None = None) -> None:
    store = get_store()
    for _ in range(3):
        row = store._fetch_one(
            sa.select(tables.tr_self_check_run_progress).where(_equals(_p.self_check_run_id, run_id)))
        if not row or row["state_rank"] >= 2:
            return
        rank = _PROGRESS_RANK.get(status, -1)
        advanced = rank > row["state_rank"]
        count = max(int(output_bytes or 0), int(row["output_bytes"]))
        if not advanced and count == row["output_bytes"]:
            return
        changed = store._execute_affected(
            sa.update(tables.tr_self_check_run_progress)
            .where(_p.self_check_run_id == run_id, _p.progress_seq == row["progress_seq"])
            .values(progress_seq=_p.progress_seq + 1, output_bytes=count,
                    state_rank=rank if advanced else row["state_rank"],
                    status=status if advanced else row["status"],
                    event_kind="state:" + status if advanced else "output", progress_at=_progress_stamp()))
        if changed:
            return


def observe_effective_progress(scope_id: str) -> dict:
    store = get_store()
    total = store._fetch_one(
        sa.select(sa.func.coalesce(sa.func.sum(_p.progress_seq), 0).label("seq"))
        .where(_equals(_p.scope_id, scope_id)))
    last = store._fetch_one(
        sa.select(_p.self_check_run_id, _p.status, _p.progress_seq, _p.output_bytes, _p.event_kind, _p.progress_at)
        .where(_equals(_p.scope_id, scope_id))
        .order_by(_p.progress_at.desc(), _p.self_check_run_id.desc()).limit(1))
    return {"seq": int(total["seq"]), "last": last}


# All scope writes share the capacity row with create_pending.
# No registry lock is held for this transaction, and no process operation is done here.
_OWNER_KEYS = ("scope_id", "ai_run_id", "hop_id", "provider_attempt_id",
               "owner_token_id", "project_id", "group_id")


class ProgressOwnerClosedError(Exception):
    """A managed provider scope ended; it must never become an independent run."""


def _ensure_owner_scope(store, owner: dict) -> dict:
    row = store._fetch_one(
        sa.select(tables.tr_self_check_owner_scopes).where(_equals(_s.scope_id, owner["scope_id"])))
    if row is None:
        store._execute(
            sa.insert(tables.tr_self_check_owner_scopes).values({k: owner[k] for k in _OWNER_KEYS}))
        row = dict(owner)
    if any(row[k] != owner[k] for k in _OWNER_KEYS):
        raise ValueError("self-check scope ownership mismatch")
    return row


def _require_progress_owner(store, owner: dict, project_id: str, group_id: str) -> None:
    if owner["project_id"] != project_id or owner["group_id"] != group_id:
        raise ValueError("self-check progress owner leaves project/group")
    if _ensure_owner_scope(store, owner).get("closed_at"):
        raise ProgressOwnerClosedError("self-check owner scope is closed")


def managed_owner_token(token_id: str, project_id: str, group_id: str) -> bool:
    return get_store()._fetch_one(
        sa.select(_s.scope_id)
        .where(_equals(_s.owner_token_id, token_id), _equals(_s.project_id, project_id),
               _equals(_s.group_id, group_id))
        .limit(1)) is not None


def close_owner_scopes(scopes: list[dict], *, boundary: str, reason: str,
                       cancel: bool) -> list[str]:
    if not scopes:
        return []
    owner = scopes[-1]
    if boundary not in ("scope", "attempt", "hop", "run"):
        raise ValueError("unknown owner boundary")
    keys = ["project_id", "group_id", "ai_run_id"]
    if boundary == "hop":
        keys.append("hop_id")
    if boundary == "attempt":
        keys.append("provider_attempt_id")
    if boundary == "scope":
        keys.append("scope_id")
    where = " AND ".join(k + " = ?" for k in keys)
    store = get_store()
    with store.transaction():
        _lock_host_capacity(store)
        # Include scopes with no children: a copied owner cannot insert after this commit.
        for scope in scopes:
            _ensure_owner_scope(store, scope)
        store._execute(
            "UPDATE tr_self_check_owner_scopes SET closed_at = COALESCE(closed_at, ?),"
            " close_reason = CASE WHEN cancel_requested = 1 THEN close_reason ELSE ? END,"
            " cancel_requested = CASE WHEN cancel_requested = 1 THEN 1 ELSE ? END"
            " WHERE " + where, [now_iso(), reason, int(cancel), *(owner[k] for k in keys)])
        return [r["scope_id"] for r in store._fetch_all(
            "SELECT scope_id FROM tr_self_check_owner_scopes WHERE " + where,
            [owner[k] for k in keys])]


def owned_cancel_runs(scope_ids: list[str] | None = None) -> list[dict]:
    owned = (
        sa.select(tables.tr_self_check_runs, _p.scope_id.label("parent_scope_id"), _s.ai_run_id, _s.hop_id,
                  _s.provider_attempt_id, _s.close_reason)
        .select_from(tables.tr_self_check_runs)
        .join(tables.tr_self_check_run_progress, _p.self_check_run_id == _r.self_check_run_id)
        .join(tables.tr_self_check_owner_scopes, sa.and_(
            _s.scope_id == _p.scope_id, _s.ai_run_id == _p.ai_run_id, _s.hop_id == _p.hop_id,
            _s.provider_attempt_id == _p.provider_attempt_id, _s.owner_token_id == _p.owner_token_id,
            _s.project_id == _r.project_id, _s.group_id == _r.group_id))
        .where(_s.cancel_requested == 1, _r.status.in_(["queued", "pending", "running"])))
    if scope_ids is not None:
        if not scope_ids:
            return []
        owned = owned.where(_s.scope_id.in_(scope_ids))
    return [_normalize_row(row) for row in get_store()._fetch_all(owned)]


def owned_cancel_run(run_id: str, scope_id: str) -> dict | None:
    return next((r for r in owned_cancel_runs([scope_id])
                 if r["self_check_run_id"] == run_id), None)


def register_owner_scope(owner: dict) -> None:
    store = get_store()
    with store.transaction():
        _lock_host_capacity(store)
        _require_progress_owner(store, owner, owner["project_id"], owner["group_id"])
