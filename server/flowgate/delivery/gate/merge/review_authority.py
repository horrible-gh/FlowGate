"""The one writer of a merge review session's ``auto_authority``.

Split out of ``review.py``. ``review`` re-exports ``record_auto_authority`` lazily (module ``__getattr__``),
so ``review.record_auto_authority`` keeps working without an import cycle. This module never imports
``review``.
"""
from __future__ import annotations

from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.infra.git.credentials import GitServiceError


def record_auto_authority(group_id: str, merge_id: int, requested_auto: bool) -> None:
    """``record_auto_authority`` — the ONLY place
    ``auto_authority`` is ever written. Called from a human-authenticated request
    at the exact moment a resolution run starts ([Invoke AI]) or a human submits a
    direct [Submit resolution], with THAT request's checkbox value; a worker token's own
    resolve submission never reaches this function.

    A TR revert/reapply conflict silently ignores this call — "does not apply to
    TR sessions" is modeled as a no-op here, not an error, because the
    generic [Invoke AI] start path calls this unconditionally for every
    resolve_conflict invocation and must not regress the pre-existing,
    already-working TR conflict AI-call flow (the earlier implementation completion criteria: no
    regression in the TR/group-update flows)."""
    session = db_git.get_session(merge_id)
    if session is None or session.get("group_id") != group_id:
        raise GitServiceError(404, "review_not_found", f"merge session {merge_id} not found")
    if db_git.session_kind(session) != db_git.SESSION_KIND_MERGE:
        return
    context = db_git.session_context(session)
    context["auto_authority"] = bool(requested_auto)
    db_git.set_session_context(merge_id, context)
