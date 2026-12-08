"""Merge-session owner addressing, subject text helpers and the group git status broadcast (moved from ``review``)."""
from __future__ import annotations

import re
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    PENDING_STATUSES, TRANSIENT_STATUSES, _emit, _is_branch_merge_session, _project_of_group,
    _session_project_id_of, db_git,
)


def _module_of(group_id: str) -> str:
    parts = (group_id or "").split(".", 2)
    return parts[1] if len(parts) == 3 else "default"


def merge_session_owner_args(
    merge_id, group_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """``(group_id, project_id)`` to address ``merge_id``'s conflict/review functions with
. A branch merge is addressed by its project and never by a group — the
    AI run that resolves it carries only the synthetic project-scoped run key. Any lookup
    failure keeps the caller's group addressing (the pre-0630 behaviour)."""
    try:
        session = db_git.get_session(int(merge_id))
    except Exception:
        return group_id, None
    if _is_branch_merge_session(session):
        return None, _session_project_id_of(session)
    return group_id, None


def merge_route_prefix(merge_id, group_id: Optional[str] = None) -> str:
    """The ``/api/v1``-relative path of ``merge_id``'s conflict/review routes."""
    owner_group, owner_project = merge_session_owner_args(merge_id, group_id)
    if owner_project:
        return f"/projects/{owner_project}/git/merge/{merge_id}"
    return f"/groups/{owner_group}/git/merge/{merge_id}"


def _owner_kw(project_id: Optional[str]) -> dict:
    """``project_id=`` only when a branch merge is being addressed, so every group call
    keeps the exact pre-0630 call shape (tests and wrappers stub these with (g, m))."""
    return {"project_id": project_id} if project_id else {}


def _session_project(session: Optional[dict]) -> Optional[str]:
    """The project that owns a merge session.

    A branch_merge row carries its project in its own column (it has no group); every
    group-owned row keeps resolving through ``_project_of_group`` exactly as before."""
    if _is_branch_merge_session(session):
        return _session_project_id_of(session)
    return _project_of_group((session or {}).get("group_id"))


def _one_line_subject(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()
# normalize_subject: collapse newlines/tabs/runs of whitespace to a
# single space and trim — the one canonical subject cleaner for every path.
normalize_subject = _one_line_subject


def _is_ascii(text: str) -> bool:
    return all(ord(ch) < 128 for ch in text)


# ── Pending-set broadcast ─────────────────────

def _count_pending(project_id: str) -> int:
    """Project-wide "finalize pending" count, recomputed from the ledger.

    Never stored (DB0005) — a denormalized counter would drift on a missed
    emit; recompute is index-covered (idx_group_git_state_project).
    """
    rows = db_git.list_states_of_project(project_id)
    return sum(1 for r in rows if (r.get("status") in PENDING_STATUSES))


def _emit_pending_changed(project_id: str, group_id: Optional[str], new_status: Optional[str]) -> None:
    _emit("git_pending_changed", project_id, group_id, {
        "project": project_id,
        "group_id": group_id,
        "status": new_status,
        "pending_count": _count_pending(project_id),
    })


def _set_status(
    group_id: str,
    status: str,
    *,
    merge_id: Optional[int] = None,
    merge_commit: Optional[str] = None,
    emit: bool = True,
) -> None:
    """Record a group's git status AND broadcast git_pending_changed (L §2.3).

    Single convergence point so no transition can silently skip the badge
    update. The transient "merging" state is recorded but not broadcast.

    ``emit=False`` lets a caller that still has a decision pending on top of this
    same status change (the deferred final approval) record the
    status now and broadcast it itself once that decision is known — never
    broadcasting a "merged" a subscriber could refresh on before the approval
    transaction it is coupled to has even run.
    """
    db_git.set_status(group_id, status, merge_id=merge_id, merge_commit=merge_commit)
    if emit and status not in TRANSIENT_STATUSES:
        _emit_pending_changed(_project_of_group(group_id), group_id, status)


def get_branch_merge_group_claim(group_id: str):
    from flowgate.delivery.gate.merge.branches import merge as branch_merge
    return branch_merge.get_branch_merge_group_claim(group_id)
