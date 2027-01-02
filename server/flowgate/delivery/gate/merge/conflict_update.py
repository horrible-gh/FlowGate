"""Group-update (and line merge) session helpers: the session context, the per-file commit
list of an update conflict, settling a new update session and the resolver run's end.

Split out of ``conflict.py``. This module imports ``conflict``; ``conflict`` re-exports
these names lazily (module ``__getattr__``), so importing them from
``flowgate.delivery.gate.merge.conflict`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.repository.git_integration import (
    is_branch_merge_session as _is_branch_merge_session,
    session_project_id as _session_project_id,
)
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.shared import stored_messages
from flowgate.delivery.gate.merge.conflict import RESOLVER_ATTEMPT_KEY, commit_group_update
from flowgate.delivery.gate.merge import resolver_continue
from flowgate.delivery.gate.merge.conflict_files import _git_text, _real_path
from flowgate.delivery.gate.merge.conflict_state import (
    AUTO_COMMIT_FAILURE_KEY,
    _COMMITS_OMITTED_RESERVE,
    _COMMITS_PER_SIDE,
    _SUBJECT_CHARS,
    _CommitsUnreadable,
    _line_session_root,
)

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def _session_context(
    group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
) -> tuple[dict, dict, str, Path]:
    """``(session, cfg, project_id, root)`` — ``root`` is the repo the conflict lives in.

    A finalize merge conflicts in the base checkout; a TR revert or reapply conflicts in the
    group's own worktree (088). That one value is the entire difference for everything
    downstream — the file list, the resolved writes, the abort — which is why the two kinds
    can share a table, a screen, a set of endpoints and an AI run at all.

    for a finalize merge the root comes from the attempt's pinned target
    (``merge_target.resolve_session_target``) — the shared base checkout for a base
    (or legacy) target, the managed target workspace otherwise. This is the ONLY
    place a conflict file read/write root is decided.

    a ``branch_merge`` session has no group. It is addressed by
    ``project_id`` (and ``group_id=None``) and its root is its managed target
    workspace. A group-addressed call can never reach it and a project-addressed call
    can never reach a group's session — the owner is part of the identity check.
    """
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(merge_id)
    if session is None or session.get("status") != "open":
        raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
    if _is_branch_merge_session(session):
        if group_id is not None or not project_id or _session_project_id(session) != project_id:
            raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
        cfg = _gs.db_git.get_config(project_id) or {}
        target = merge_target.resolve_session_target(session)
        if target.root is None:
            raise GitServiceError(409, "invalid_state", "target checkout is not available")
        return session, cfg, project_id, target.root
    if project_id is not None or session.get("group_id") != group_id:
        raise GitServiceError(404, "not_found", f"merge session {merge_id} not found")
    cfg, _state, project_id, _base_root, wt_path = _gs._finalize_context(group_id)
    if _gs.db_git.session_kind(session) in _gs.db_git.TR_SESSION_KINDS:     # a line's merge, or its rewind
        line_root = _line_session_root(session, _state, project_id)
        if line_root is not None:
            return session, cfg, project_id, line_root
    if _gs.db_git.session_kind(session) in _gs.db_git.WORKTREE_SESSION_KINDS:
        return session, cfg, project_id, wt_path
    target = merge_target.resolve_session_target(session)
    if target.root is None:
        raise GitServiceError(409, "invalid_state", "target checkout is not available")
    return session, cfg, project_id, target.root


def update_conflict_commits(group_id: str, merge_id: int, *, max_chars: Optional[int] = None) -> str:
    """for every remaining file of an open update (pull) session, the commits that
    changed it on each side since the merge base (path-limited, one line each, bounded per side).

    "" for any other session kind or when no conflicted file remains. When any read the list
    depends on fails -- MERGE_HEAD, the merge base, or one file's ``git log`` exiting non-zero --
    a warning is logged and "" is returned: the whole list is left out rather than sent with a
    side wrongly shown as "없음". An empty ``git log`` that exits 0 is the valid "no commit" case.

    ``max_chars`` bounds the whole returned text: files are listed while they fit, the rest are
    counted in one closing line, and "" is returned when not even the first file fits."""
    from flowgate.delivery.gate.merge import review as _gs
    if max_chars is not None and max_chars <= 0:
        return ""
    try:
        if _gs.db_git.session_kind(_gs.db_git.get_session(merge_id)) != _gs.db_git.SESSION_KIND_GROUP_UPDATE:
            return ""
        _session, _cfg, _project_id, root = _session_context(group_id, merge_id)
        paths = list(_gs.db_git.remaining_conflicts(merge_id))
        if not paths:
            return ""

        def git(what, args):
            proc = _gs._run_git(args, cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
            if proc.returncode != 0:
                raise _CommitsUnreadable(
                    f"{what}: git exit {proc.returncode}: {_git_text(proc.stderr).strip()[:200]}")
            return _git_text(proc.stdout)
        theirs = git("MERGE_HEAD", ["rev-parse", "--verify", "--quiet", "MERGE_HEAD^{commit}"]).strip()
        if not theirs:
            raise _CommitsUnreadable("MERGE_HEAD: empty")
        base = git("merge-base", ["merge-base", "HEAD", theirs]).strip()
        if not base:
            raise _CommitsUnreadable("merge-base: empty")
        text = f"양쪽에서 파일을 바꾼 커밋 (병합 기준점 {base[:10]} 이후, 쪽마다 최근 {_COMMITS_PER_SIDE}개까지)"
        limit = None if max_chars is None else max_chars - _COMMITS_OMITTED_RESERVE
        for index, path in enumerate(paths):
            block = [f"- `{path}`"]
            for label, tip in (("우리 쪽(HEAD)", "HEAD"), ("상대 쪽(MERGE_HEAD)", theirs)):
                rows = git(f"log {label} {path}", [
                    "--literal-pathspecs", "log", f"-n{_COMMITS_PER_SIDE + 1}", "--format=%h %s",
                    f"{base}..{tip}", "--", _real_path(path)]).splitlines()
                shown = "; ".join(row[:_SUBJECT_CHARS] for row in rows[:_COMMITS_PER_SIDE])
                block.append(f"  - {label}: {shown or '없음'}{' …' if len(rows) > _COMMITS_PER_SIDE else ''}")
            piece = "\n" + "\n".join(block)
            if limit is not None and len(text) + len(piece) > limit:
                if index == 0:
                    _log.info("update conflict commits left out (length budget %s): group=%s merge=%s",
                              max_chars, group_id, merge_id)
                    return ""
                text += f"\n- 나머지 충돌 파일 {len(paths) - index}개는 지시 길이 한도로 목록에서 뺐습니다."
                break
            text += piece
        return text
    except Exception:  # noqa: BLE001 - guidance only; _CommitsUnreadable and anything else
        _log.warning("update conflict commits unreadable, list left out: group=%s merge=%s",
                     group_id, merge_id, exc_info=True)
        return ""


def settle_new_update_session(group_id: Optional[str], merge_id: int, root: Path, cfg: dict) -> tuple[dict, Optional[dict]]:
    """what every newly opened update session (pull and its reconstruction) goes
    through. Records each file's conflict kind and separates line-ending-only files
    (``apply_eol_separation``); when no conflict is left, commits at once
    (``commit_group_update``) so the run does not wait on an empty session.

    Returns ``(eol outcome, committed or None)``. A failed commit never leaves an open
    session with nothing to resolve: a failed record has already undone the merge and
    closed the session; a failed ``git commit`` undoes the merge here (``merge --abort``,
    and the reconstruction's original tip), keeps why on the session, closes it as
    aborted, and the error goes up to the caller - and from there to the Git run."""
    from flowgate.delivery.gate.merge import review as _gs
    eol = _gs.apply_eol_separation(merge_id, root) or {}
    # "nothing left" needs a session that holds files, every one of them resolved.
    if not _gs.db_git.session_files(merge_id) or _gs.db_git.remaining_conflicts(merge_id):
        return eol, None
    try:
        return eol, commit_group_update(group_id, merge_id, root, cfg)
    except Exception as exc:
        session = _gs.db_git.get_session(merge_id)
        if (session or {}).get("status") != "open":
            raise
        context = _gs.db_git.session_context(session)
        _log.warning("update auto-commit failed merge=%s group=%s code=%s",
                     merge_id, group_id, getattr(exc, "code", None), exc_info=True)
        try:
            if _gs._rev_parse(root, "MERGE_HEAD"):
                _gs._abort_merge(root, reason="update_auto_commit_failed")
            if context.get("reconstruct_head"):
                from flowgate.delivery.gate.merge.finalize.reconstruct import restore
                restore(root, context)
        finally:
            from flowgate.infra.db.connection import now_iso
            context[AUTO_COMMIT_FAILURE_KEY] = {
                "code": str(getattr(exc, "code", None) or "git_error"),
                "reason": getattr(exc, "diagnostic", None), "at": now_iso(),
            }
            _gs.db_git.set_session_context(merge_id, context)
            _gs.db_git.close_session(merge_id, "aborted")
        raise


def note_resolver_finished(merge_id: int, run: dict) -> bool:
    """Record why conflicts remain after the resolver hands control back to the user.

    Prefer the last refusal over the run's exit reason. Return false while the server continues resolving.
    """
    with resolver_continue.LOCK:
        return _note_resolver_finished(merge_id, run)


def _note_resolver_finished(merge_id: int, run: dict) -> bool:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.db.connection import now_iso
    session = _gs.db_git.get_session(int(merge_id))
    if not session or session.get("status") != "open":
        return False
    context = _gs.db_git.session_context(session)
    remaining = len(_gs.db_git.remaining_conflicts(int(merge_id)))
    if not remaining:
        if context.pop(resolver_continue.STATE_KEY, None) is not None:
            _gs.db_git.set_session_context(int(merge_id), context)
        return False
    if resolver_continue.superseded(context, run):
        return False   # an earlier run's late end: the session goes on from a newer run
    # Read before ``after_run`` drops the progress (and its stop mark). A stop often kills the run (exit code -9):
    # that is the person's stop, not an AI failure.
    state = context.get(resolver_continue.STATE_KEY)
    stopped = resolver_continue.end_reason(run) == "cancelled" or (
        isinstance(state, dict) and state.get("run_id") == run.get("run_id") and bool(state.get("cancelled")))
    if resolver_continue.after_run(context, run, remaining):
        _gs.db_git.set_session_context(int(merge_id), context)
        resolver_continue.ensure_loop()
        return False
    run_id = run.get("run_id")
    previous = context.get(RESOLVER_ATTEMPT_KEY) or {}
    attempt = dict(previous) if previous.get("run_id") == run_id else {
        "run_id": run_id, "path": None, "lines": [], "line_count": 0,
        "code": str(run.get("stop_code") or run.get("end_reason") or "no_resolution"),
        "provider": run.get("provider_name") or run.get("provider_id"),
    }
    values = None if stopped else resolver_continue.ai_failure_values(run)
    if stopped:
        attempt["code"] = "cancelled"
        attempt.pop("reason_summary", None)
        attempt.pop(stored_messages.FAILURE_KEY, None)
    elif values:
        text = stored_messages.failure_text(values, "ko")
        attempt.update({"code": "ai_error", "reason_summary": stored_messages.summary_line(text),
                        stored_messages.FAILURE_KEY: values})
    attempt.update(state="failed", at=now_iso(), remaining=remaining)
    context[RESOLVER_ATTEMPT_KEY] = attempt
    _gs.db_git.set_session_context(int(merge_id), context)
    project_id = _session_project_id(session)
    if project_id and session.get("group_id"):
        # The conflict card and the run box read again now, also in a tab that was not polling.
        _gs._emit("git_status_changed", project_id, session.get("group_id"), {
            "project": project_id, "group_id": session.get("group_id"),
            "merge_id": int(merge_id), "reason": "resolver_failed",
        })
    return True
