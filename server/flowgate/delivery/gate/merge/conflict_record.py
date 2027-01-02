"""What a conflict resolution leaves on its session: the commit and record of a group update
with no conflict left, and the outcome of the last AI resolver run (``resolver_attempt``).

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from flowgate.delivery.gate.merge.conflict_state import (
    UPDATE_RECORD_FAILURE_KEY,
    _rejection_summary,
    _resolver_run_provider,
)

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def commit_group_update(group_id: Optional[str], merge_id: int, root: Path, cfg: dict) -> dict:
    """Commit an update session with no conflict left, record it and close the session.
    The caller holds the Group's G. Returns ``{merge_commit, source_ref, source_sha, result_head}``."""
    from flowgate.delivery.gate.merge import review as _gs
    update_context = _gs.db_git.session_context(_gs.db_git.get_session(merge_id))
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "commit", "-m", "Merge updated base into group"],
        cwd=root,
        author_env=_author_env_from_cfg(cfg),
    )
    if proc.returncode != 0:
        raise GitServiceError(
            500, "git_error", "Git command failed",
            diagnostic=_gs._last_line(proc.stderr),
        )
    head = _gs._run_git(["rev-parse", "--short", "HEAD"], cwd=root)
    merge_commit = (head.stdout or "").strip() or None
    recorded = _record_group_update_resolution(
        group_id, merge_id, root, update_context, cfg,
    )
    if not update_context.get("reconstruct_head"):
        _gs.db_git.close_session(merge_id, "done")
    return {
        "merge_commit": merge_commit,
        "source_ref": recorded.get("source_ref"),
        "source_sha": recorded.get("source_sha"),
        "result_head": recorded.get("result_head"),
    }


def _record_group_update_resolution(
    group_id: Optional[str], merge_id: int, root: Path, context: dict, cfg: dict,
) -> dict:
    """the resolved update advances the scope floor to the
    source SHA the session pinned when it opened.  A session opened before that pin
    existed records nothing (the floor stays at the older, over-inclusive value).  A
    failed record undoes the merge commit and closes the session as aborted, so an
    update is never reported successful with a mismatched floor.  The job of the
    pull's card is stored with the record; a Flow built again has none."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base import scope as scope_base
    source_sha = context.get("source_sha")
    if not group_id or not source_sha:
        return {}
    project_id = _gs._project_of_group(group_id)

    def ask_card(result_head: str) -> None:
        from flowgate.delivery.gate.jobs import store as job_store
        before = scope_base.rev_commit(root, "HEAD^1")
        if not before:
            raise GitServiceError(500, "git_error", "the commit before the resolved update is unreadable")
        job_store.insert_pull_card(project_id, group_id, start_head=before, result_head=result_head)

    try:
        from flowgate.infra.db.connection import get_store
        with get_store().transaction():
            recorded = scope_base.record_update(
                project_id, group_id, root, source_ref=context.get("source_ref") or source_sha,
                source_sha=source_sha, floor_before=context.get("floor_before") or "",
                path="conflict", merge_id=merge_id, config=cfg,
                recorded_with=None if context.get("reconstruct_head") else ask_card,
            )
            if context.get("reconstruct_head"):
                _gs.db_git.close_session(merge_id, "done")
        return recorded
    except Exception as exc:
        if context.get("reconstruct_head"):
            from flowgate.delivery.gate.merge.finalize.reconstruct import restore
            restore(root, context)
        else:
            _gs._run_git(["reset", "--hard", "HEAD^1"], cwd=root)
        # The resolution was accepted and committed, and is undone here.
        # That used to leave an aborted session and nothing else - the Git run waiting on it
        # could only say "conflict session aborted". Keep why on the session before closing it.
        code = getattr(exc, "code", None) or "group_work_base_record_failed"
        details = getattr(exc, "details", None)
        reason = details.get("reason") if isinstance(details, dict) else None
        _log.warning(
            "update conflict resolution undone merge=%s group=%s code=%s reason=%s exception_type=%s",
            merge_id, group_id, code, reason, type(exc).__name__,
        )
        try:
            from flowgate.infra.db.connection import now_iso
            failed_session = _gs.db_git.get_session(merge_id)
            failed_context = _gs.db_git.session_context(failed_session) if failed_session else {}
            failed_context[UPDATE_RECORD_FAILURE_KEY] = {
                "code": str(code), "reason": reason, "at": now_iso(),
            }
            ledger_commit = details.get("ledger_commit") if isinstance(details, dict) else None
            if ledger_commit:
                failed_context[UPDATE_RECORD_FAILURE_KEY]["ledger_commit"] = str(ledger_commit)
            _gs.db_git.set_session_context(merge_id, failed_context)
        except Exception as note_exc:   # diagnostics only: the abort below still happens
            _log.warning(
                "update record failure not kept merge=%s exception_type=%s",
                merge_id, type(note_exc).__name__,
            )
        _gs.db_git.close_session(merge_id, "aborted")
        raise


# ── What became of the last AI resolver run, kept on the session ──────────
#
# A refused submission used to be known only to the run that made it: the run retried until its
# turns were spent and ended, the session stayed open, and neither the conflict card nor the Git
# execution waiting on the session could say that the AI had failed, let alone why. The session
# context now keeps ``resolver_attempt``: {run_id, state: "rejected" | "failed", code, path,
# lines, at}. ``rejected`` = the run is (or was) still trying; ``failed`` = the run ended and
# conflicts are left. A later accepted submission removes it.
RESOLVER_ATTEMPT_KEY = "resolver_attempt"


def note_resolver_rejection(merge_id: int, run_id: Optional[str], code: str, details: Optional[dict]) -> None:
    """Record a refused AI submission on its session. Never fails the refusal itself."""
    if not run_id:
        return
    try:
        from flowgate.delivery.gate.merge import review as _gs
        from flowgate.infra.db.connection import now_iso
        session = _gs.db_git.get_session(merge_id)
        if not session or session.get("status") != "open":
            return
        context = _gs.db_git.session_context(session)
        provider_id, provider_name = _resolver_run_provider(run_id)
        context[RESOLVER_ATTEMPT_KEY] = {
            "run_id": run_id, "state": "rejected", "code": code,
            "provider": provider_name or provider_id, "at": now_iso(),
            **_rejection_summary(code, details),
        }
        _gs.db_git.set_session_context(merge_id, context)
    except Exception as exc:   # diagnostics only: the 422 still goes out
        _log.warning("resolver rejection not recorded merge=%s exception_type=%s", merge_id, type(exc).__name__)


def _clear_resolver_attempt(merge_id: int) -> None:
    try:
        from flowgate.delivery.gate.merge import review as _gs
        session = _gs.db_git.get_session(merge_id)
        if not session or session.get("status") != "open":
            return
        context = _gs.db_git.session_context(session)
        if context.pop(RESOLVER_ATTEMPT_KEY, None) is not None:
            _gs.db_git.set_session_context(merge_id, context)
    except Exception as exc:
        _log.warning("resolver attempt not cleared merge=%s exception_type=%s", merge_id, type(exc).__name__)


def resolver_attempt(session: Optional[dict]) -> Optional[dict]:
    """The session's last AI attempt record in the request's language, or None."""
    from flowgate.delivery.gate.merge import review as _gs
    value = _gs.db_git.session_context(session).get(RESOLVER_ATTEMPT_KEY) if session else None
    return stored_messages.resolver_attempt(value, request_locale.current_locale()) if isinstance(value, dict) else None


def resolver_continuing(session: Optional[dict]) -> Optional[dict]:
    from flowgate.delivery.gate.merge import resolver_continue
    return resolver_continue.continuing(session)
