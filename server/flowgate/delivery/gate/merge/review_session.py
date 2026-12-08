"""Merge review session lookup, the conversation brief and the review file diff (moved from ``review``)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GitServiceError, _MERGE_REVIEW_KINDS, _is_branch_merge_session, _log, _session_project_id_of,
    _validate_blob_path, db_git, merge_target, tr_conflict_review_file_diff,
)
from flowgate.delivery.gate.merge.review_common import (
    _owner_kw, _session_project,
)
from flowgate.delivery.gate.merge.review_diff_side import (
    _diff_side_from_commit, _diff_status,
)


def _review_session_of_owner(
    group_id: Optional[str], merge_id: int, project_id: Optional[str] = None,
) -> dict:
    """The session ``merge_id`` if it belongs to the caller's owner, else 404.

    a group route passes its ``group_id`` (and no ``project_id``); a
    project-scoped branch-merge route passes ``project_id`` and ``group_id=None``.
    Neither can reach the other owner's session."""
    session = db_git.get_session(merge_id)
    if session is None:
        raise GitServiceError(404, "review_not_found", f"merge session {merge_id} not found")
    if _is_branch_merge_session(session):
        if group_id is not None or not project_id or _session_project_id_of(session) != project_id:
            raise GitServiceError(404, "review_not_found", f"merge session {merge_id} not found")
    elif project_id is not None or session.get("group_id") != group_id:
        raise GitServiceError(404, "review_not_found", f"merge session {merge_id} not found")
    return session


def _merge_review_session(
    group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
) -> tuple[dict, dict, str, Path, str]:
    """``(session, context, project_id, base_root, base_branch)`` for a general
    merge review session, or raises 404/409 when this merge_id is not one.

    ``base_root``/``base_branch`` are the attempt's PINNED target root
    and branch (``merge_target.resolve_session_target``) — the shared base checkout
    only for a base/legacy target, the managed workspace otherwise. Every review
    step (diff, conversation, write plan, reject/re-review, approve) reads them here.
    an ordinary branch merge (owner ``branch_merge``) is reviewed by the
    same code, addressed by ``project_id``."""
    session = _review_session_of_owner(group_id, merge_id, project_id)
    if db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
        raise GitServiceError(409, "review_not_ready", "not a general merge review session")
    context = db_git.session_context(session)
    project_id = _session_project(session)
    target = merge_target.resolve_session_target(session)
    if target.root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not provisioned")
    return session, context, project_id, target.root, target.target_branch


def _touch_review_activity(merge_id: int) -> None:
    """Record a real review operation as activity for the sweep TTL — best-effort, a
    timestamp write must never fail the operation itself.

    task 4(c): called from operations only (a review
    conversation turn); the review GET (``get_merge_review`` / ``tr_conflict_review``)
    no longer calls it — reading is not activity."""
    try:
        db_git.touch_session(merge_id)
    except Exception:
        _log.warning("review touch failed for merge %s", merge_id, exc_info=True)


def _is_tr_conflict_merge(group_id: Optional[str], merge_id: int, project_id: Optional[str]) -> bool:
    """A group-addressed review call naming an open TR revert/reapply conflict session."""
    if project_id is not None or group_id is None:
        return False
    session = db_git.get_session(merge_id)
    return (
        session is not None
        and session.get("group_id") == group_id
        and db_git.session_kind(session) in db_git.TR_SESSION_KINDS
    )


def _branch_merge_review_fields(session: dict, context: dict) -> dict:
    if not _is_branch_merge_session(session):
        return {}
    from flowgate.delivery.gate.merge.branches import merge as _branch_merge
    info = context.get("branch_merge") or {}
    return {
        "project_id": _session_project_id_of(session),
        "source_branch": info.get("source_branch"),
        "target_branch": info.get("target_branch"),
        "push": bool(info.get("push")),
        "resolver_type": _branch_merge.resolver_type(context),
    }


def review_conversation_brief(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    """What a review-conversation run has to be told about the review it is answering
.

    A chat turn on the approval screen used to be launched with the ORDINARY conflict
    mention: "two branches changed the same lines, resolve every conflict, call the bound
    resolve endpoint", plus a dump of a conflict session that is empty by then because the
    conflicts were resolved before the review even opened. The run therefore answered the
    prompt it was given instead of the question it was asked -- "conflict_count: 0, chunks:
    [], there is nothing to resolve, tell me what is confusing" -- and it could not resolve a
    reference like "what was the problem THIS time?", because not one turn of the
    conversation was ever handed to it.

    Deliberately does NOT go through get_merge_review: that materializes the pending run and
    takes the project git lock, and this is called from inside `send_review_message`'s
    `start_run()` -- before the turn is even recorded. A plain session read is all it needs.
    """
    try:
        session = _review_session_of_owner(group_id, merge_id, project_id)
    except GitServiceError:
        return {}
    context = db_git.session_context(session)
    return {
        "review_state": context.get("review_state"),
        "base_head": context.get("base_head"),
        "merge_head": context.get("merge_head"),
        "resolver_provider": context.get("resolver_provider"),
        "changes": context.get("changes") or [],
        "conversation": context.get("conversation") or [],
        "last_error": context.get("last_error"),
        "held_test_operations": context.get("held_test_operations") or [],
    }


def read_merge_review_file_diff(
    group_id: Optional[str], merge_id: int, path: str, *, project_id: Optional[str] = None,
) -> dict:
    """Old(``base_head``)/new(``snapshot_tree``) content of one changed path in the
    frozen candidate — the review screen's per-file expand, reusing the same
    old/new payload shape ``read_group_file_diff`` already returns so the client's
    existing file-diff viewer needs no new prop shape."""
    _validate_blob_path(path)
    if _is_tr_conflict_merge(group_id, merge_id, project_id):
        return tr_conflict_review_file_diff(group_id, merge_id, path)
    normalized = path.replace("\\", "/")
    _session, context, _project_id, base_root, _base_branch = _merge_review_session(
        group_id, merge_id, **_owner_kw(project_id),
    )
    if not context.get("snapshot_tree"):
        raise GitServiceError(409, "review_not_ready", "this merge has not reached review yet")
    old = _diff_side_from_commit(base_root, context.get("base_head"), normalized)
    new = _diff_side_from_commit(base_root, context.get("snapshot_tree"), normalized)
    return {"ok": True, "data": {
        "group_id": group_id, "merge_id": merge_id, "path": path,
        "status": _diff_status(old, new, path), "old": old, "new": new,
    }}
