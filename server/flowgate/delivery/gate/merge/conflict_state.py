"""Conflict-session state shared by the resolve, abort and TR paths: context keys, the
frozen TR candidate, resolver-attempt summaries and the abort / force-cleanup helpers.

Split out of ``conflict.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.conflict`` still exports them. This module must not import
``conflict`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


# ── TR revert/reapply conflict session (migration 088) ───────────────
#
# Before this block a conflicted revert was a dead end with a `retryable=false` label on
# it: the loop wiped the index and told the person to go fix their worktree by hand. The
# machinery for the opposite outcome already existed one module over — the finalize merge
# keeps its conflict as a session row, the Git status panel opens an inline editor on that
# row, and an AI can be handed a token bound to that merge_id and asked to resolve it. All
# of it is keyed on a merge session, so the whole change is: let a TR conflict BE one.

# `context.review_state`. Two values, and the gap between them is the point: a TR conflict
# that has been resolved is NOT a TR conflict that has been committed.
TR_CONFLICT_REVIEW_OPEN = "open"
TR_CONFLICT_REVIEW_RESOLVED = "resolved"
# ``context.abort_failure.trigger`` of a failed Graph
# attempt merge give-up (person, sweep or Stop).
GRAPH_ATTEMPT_ABORT_TRIGGER = "graph_attempt_abort"


# the context key of a conflict session the Graph Time Machine parked (= ``git_revert.CONTEXT_KEY``)
GRAPH_TIME_MACHINE_KEY = "graph_time_machine"

# ``details.reason`` of an abort refused with nothing changed: the branch holds a commit made since the work began
BRANCH_MOVED = "branch_moved"
# in the context of a ``group_update`` session that is given up only back to where its pull started: that commit
UPDATE_START_KEY = "update_start_head"


def update_moved(context: dict, root: Path) -> bool:
    """The branch left the commit the session's pull started from. Never for a session that names none."""
    from flowgate.delivery.gate.merge import review as _gs
    start = context.get(UPDATE_START_KEY)
    return bool(start) and _gs._rev_parse(root, "HEAD") != start


def _revert_in_flight(wt_path: Path) -> bool:
    """Is a `revert --no-commit` still open in this worktree?

    ``REVERT_HEAD`` is asked for through ``rev-parse --git-path`` rather than by joining
    ``.git``: a group slot is a real ``git worktree``, so its ``.git`` is a FILE pointing at
    the shared gitdir and every ``wt / ".git" / "X"`` test would answer False forever.
    """
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["rev-parse", "--git-path", "REVERT_HEAD"],
        cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        return False
    raw = (proc.stdout or "").strip()
    if not raw:
        return False
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = wt_path / candidate
    return candidate.exists()


def _set_tr_review_state(merge_id: int, review_state: str) -> None:
    """Move a TR conflict session between `open` and `resolved` (read-modify-write)."""
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(merge_id)
    context = _gs.db_git.session_context(session)
    context["review_state"] = review_state
    _gs.db_git.set_session_context(merge_id, context)


def tr_conflict_session(group_id: str) -> Optional[dict]:
    """This group's open TR conflict session as a screen needs it, or None.

    Best-effort by construction: it feeds a panel block, and a group whose session table
    cannot be read should render without that block rather than fail the whole panel.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        session = _gs.db_git.get_open_session_by_group(group_id)
    except Exception:
        _log.warning("tr conflict session lookup failed for %s", group_id, exc_info=True)
        return None
    kind = _gs.db_git.session_kind(session) if session else None
    if not session or kind not in _gs.db_git.TR_SESSION_KINDS:
        return None
    merge_id = int(session["merge_id"])
    context = _gs.db_git.session_context(session)
    try:
        files = [row["path"] for row in _gs.db_git.session_files(merge_id)]
        remaining = _gs.db_git.remaining_conflicts(merge_id)
    except Exception:
        files, remaining = [], []
    return {
        "merge_id": merge_id,
        "kind": kind,
        "doc_id": context.get("doc_id"),
        "doc_code": context.get("doc_code"),
        "subject": context.get("subject"),
        "files": files,
        "remaining": remaining,
        "review_state": context.get("review_state") or TR_CONFLICT_REVIEW_OPEN,
    }


def _graph_merge_owned(group_id: str, merge_id: int, root: Path) -> dict:
    """under G: the ``graph_attempt_merge`` session is still open and the merge in flight
    in the group worktree, if any, is its own (``MERGE_HEAD`` = its result). Returns its fresh context."""
    from flowgate.delivery.gate.merge import review as _gs
    fresh = _gs.db_git.get_session(merge_id)
    if fresh is None or fresh.get("status") != "open" or fresh.get("group_id") != group_id:
        raise GitServiceError(409, "invalid_state", f"merge session {merge_id} is no longer open")
    context = _gs.db_git.session_context(fresh)
    merge_head = _gs._rev_parse(root, "MERGE_HEAD")
    if merge_head is not None and merge_head != context.get("target_sha"):
        raise GitServiceError(409, "invalid_state", "the merge in flight is not this session's")
    return context


def _freeze_tr_candidate(root: Path, context: dict) -> dict:
    """the TR conflict's review candidate, frozen like a merge's.

    A TR conflict used to end at ``review_state='resolved'`` with no record of WHAT was
    resolved, so the commit press could not tell the tree it was shown from the tree it
    commits. This records the same fields the merge review gate reads (``base_head``,
    ``snapshot_tree``, ``changes``, ``review_fingerprint``) so the common review screen can
    show the diff and ``approve`` can demand the fingerprint the person actually saw.
    There is no MERGE_HEAD in a revert; the reverted commit stands in for it in the
    fingerprint so two TRs resolving to the same tree still fingerprint differently.
    """
    from flowgate.delivery.gate.merge import review as _gs
    unmerged = _gs._unmerged_paths(root)
    if unmerged:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"git still reports {len(unmerged)} unmerged path(s)",
        )
    base_head = _gs._rev_parse(root, "HEAD")
    write_tree = _gs._run_git(["write-tree"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(write_tree.stderr))
    snapshot_tree = (write_tree.stdout or "").strip()
    ls = _gs._run_git(["ls-tree", "-r", "-z", snapshot_tree], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if ls.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(ls.stderr))
    manifest = _gs._parse_ls_tree_z(ls.stdout or "")
    diff_proc = _gs._run_git(
        ["diff", "--name-status", "-M", "-z", base_head or "", snapshot_tree, "--"],
        cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(diff_proc.stderr))
    return {
        "base_head": base_head,
        "snapshot_tree": snapshot_tree,
        "changes": _gs._parse_name_status_manifest(diff_proc.stdout or ""),
        "review_fingerprint": _gs._compute_review_fingerprint(
            base_head, context.get("target_sha"), None, manifest,
        ),
    }


def _live_tr_candidate_matches(root: Path, context: dict) -> bool:
    """Is the tree the TR commit would record RIGHT NOW the one that was reviewed?"""
    from flowgate.delivery.gate.merge import review as _gs
    if _gs._unmerged_paths(root):
        return False
    if _gs._rev_parse(root, "HEAD") != context.get("base_head"):
        return False
    write_tree = _gs._run_git(["write-tree"], cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        return False
    return (write_tree.stdout or "").strip() == context.get("snapshot_tree")


def _tr_review_context(group_id: str, merge_id: int) -> tuple[dict, dict, Path]:
    """``(session, context, root)`` of a resolved TR conflict, freezing a candidate for a
    session parked before 0668 (resolved, but never fingerprinted)."""
    from flowgate.delivery.gate.merge import review as _gs
    session, _cfg, _project_id, root = _gs._session_context(group_id, merge_id)
    if _gs.db_git.session_kind(session) not in _gs.db_git.TR_SESSION_KINDS:
        raise GitServiceError(409, "review_not_ready", "not a TR conflict session")
    context = _gs.db_git.session_context(session)
    if context.get("review_state") != TR_CONFLICT_REVIEW_RESOLVED:
        raise GitServiceError(409, "review_not_ready", "this conflict has not been resolved yet")
    if not context.get("review_fingerprint"):
        context.update(_freeze_tr_candidate(root, context))
        _gs.db_git.set_session_context(merge_id, context)
    return session, context, root


def tr_conflict_review_file_diff(group_id: str, merge_id: int, path: str) -> dict:
    """Old(``base_head``)/new(``snapshot_tree``) of one path in a TR review candidate."""
    from flowgate.delivery.gate.merge import review as _gs
    normalized = path.replace("\\", "/")
    _session, context, root = _tr_review_context(group_id, merge_id)
    old = _gs._diff_side_from_commit(root, context.get("base_head"), normalized)
    new = _gs._diff_side_from_commit(root, context.get("snapshot_tree"), normalized)
    return {"ok": True, "data": {
        "group_id": group_id, "merge_id": merge_id, "path": path,
        "status": _gs._diff_status(old, new, path), "old": old, "new": new,
    }}


def _line_session_root(session: dict, state: Optional[dict], project_id: str) -> Optional[Path]:
    """the worktree of the Flow line a ``graph_attempt_merge`` session merges into, or None (line 1, a session
    opened before lines: the group worktree). The context's ``line_branch`` must be a line branch of the group branch
    (``line_branch_name``: ``_02`` or ``fg/line/.../02``...); anything else is refused, never resolved in some other
    tree."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.worktree.service import line_branch_no
    branch = (_gs.db_git.session_context(session) or {}).get("line_branch")
    if not branch:
        return None
    group_branch = str((state or {}).get("branch") or "")
    if line_branch_no(group_branch, branch) is None:
        raise GitServiceError(409, "invalid_state", "the merge session names a branch that is not a line of its group")
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(409, "invalid_state", "line worktree is not available")
    return _gs.src_root(project_name, branch)


def resolve_conflict_src_root(
    group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None,
) -> Path:
    """Return the checked-out root that owns the validated open conflict session."""
    from flowgate.delivery.gate.merge import review as _gs
    _session, _cfg, _project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    return root


def _group_update_refs(kind: str, context: dict, root: Path) -> Optional[dict]:
    """``{"ours", "theirs"}`` of an update conflict: the group worktree's HEAD and the base
    commit being merged into it. None for any other kind, a rebuild session, or when HEAD
    cannot be read."""
    from flowgate.delivery.gate.merge import review as _gs
    if kind != _gs.db_git.SESSION_KIND_GROUP_UPDATE or context.get("reconstruct_head"):
        return None
    theirs = context.get("source_sha")
    if not theirs:
        return None
    try:
        proc = _gs._run_git(["rev-parse", "HEAD"], cwd=root)
    except Exception:
        return None
    ours = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    return {"ours": ours, "theirs": theirs} if ours else None


_COMMITS_PER_SIDE, _SUBJECT_CHARS = 5, 100
# room kept inside ``max_chars`` for the closing "N files left out" line.
_COMMITS_OMITTED_RESERVE = 80


class _CommitsUnreadable(Exception):
    """A git read the commit list depends on failed (as opposed to an empty, valid answer)."""


AUTO_COMMIT_FAILURE_KEY = "auto_commit_failure"


UPDATE_RECORD_FAILURE_KEY = "update_record_failure"


def update_record_failure(session: Optional[dict]) -> Optional[dict]:
    """``{code, reason, at}`` when this update-conflict session was closed because its
    accepted resolution could not be recorded (the merge commit was undone), else None."""
    from flowgate.delivery.gate.merge import review as _gs
    value = _gs.db_git.session_context(session).get(UPDATE_RECORD_FAILURE_KEY) if session else None
    return value if isinstance(value, dict) else None


_RESOLVER_ATTEMPT_MAX_LINES = 3
_RESOLVER_ATTEMPT_LINE_CHARS = 160


def _rejection_summary(code: str, details: Optional[dict]) -> dict:
    """``{path, lines}`` of a refused submission: the first file and the lines it lost."""
    rows = []
    if isinstance(details, dict):
        rows = list(details.get("supersede_invalid") or []) + list(details.get("files") or [])
    path = next((row.get("path") for row in rows if isinstance(row, dict) and row.get("path")), None)
    lines: list[str] = []
    for row in rows:
        for line in (row.get("removed_lines") or []) if isinstance(row, dict) else []:
            text = str(line).strip()[:_RESOLVER_ATTEMPT_LINE_CHARS]
            if text and text not in lines:
                lines.append(text)
    return {"path": path, "lines": lines[:_RESOLVER_ATTEMPT_MAX_LINES], "line_count": len(lines)}


def _resolver_run_provider(run_id: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """``(provider_id, provider_name)`` of the AI run that produced this
    resolution, or ``(None, None)`` for a human-typed resolution or an unknown
    run — best-effort, a lookup failure must never break the resolve response."""
    if not run_id:
        return None, None
    try:
        from flowgate.ai.invoke.engine import diagnostics as ai_diagnostics

        payload = ai_diagnostics.get_run_detail(run_id)
        return payload.get("provider_id"), payload.get("provider_name")
    except Exception:
        return None, None


# ── abort unblocking ─────────────────────────────────────

# The resolve refusal for a session whose workspace is no longer merging.
MERGE_NOT_IN_PROGRESS = "merge_not_in_progress"
# Session kinds whose conflict lives in an in-flight `git merge` (MERGE_HEAD on disk).
_MERGE_HEAD_SESSION_KINDS = ("merge", "branch_merge", "group_update")
FORCE_CLEANUP_CODE = "admin_force_cleanup"


def _merge_head_observed(root: Path) -> Optional[bool]:
    """MERGE_HEAD present (True), absent (False) or not observable (None) in ``root`` —
    the sweep's tri-state reader, so a failed read is never taken for "absent"."""
    from flowgate.delivery.gate.merge.cleanup import _observe_merge_head
    return _observe_merge_head(root)


def _abort_failed_error(
    proc, merge_id: Optional[int], *, recovery: Optional[str] = "force_cleanup",
) -> GitServiceError:
    """The abort failure as the client sees it: code stays ``git_error`` (existing
    screens), git's own one-line reason rides in ``error.details.reason`` and
    ``error.params.reason``; ``details.recovery = "force_cleanup"`` names the way out
    (``None`` for a session the admin force cleanup does not cover, e.g. a Graph
    attempt merge)."""
    from flowgate.delivery.gate.merge import review as _gs
    reason = getattr(proc, "reason", None) or _gs._git_reason_line(getattr(proc, "stderr", ""))
    return GitServiceError(
        500, "git_error", "Merge abort failed",
        details={
            "reason": reason,
            "returncode": getattr(proc, "returncode", None),
            "merge_id": merge_id,
            "recovery": recovery,
        },
        params={"reason": reason},
        diagnostic=reason,
    )


def _raise_if_merge_gone(session: dict, root: Path, merge_id: int) -> None:
    """Refuse a resolution for a merge-kind session whose workspace observably has no
    MERGE_HEAD. 409 ``merge_not_in_progress`` with a one-line reason and
    ``next_action="abort"`` — the abort now closes such a session as already cleaned."""
    from flowgate.delivery.gate.merge import review as _gs
    if _gs.db_git.session_kind(session) not in _MERGE_HEAD_SESSION_KINDS:
        return
    if _merge_head_observed(root) is not False:
        return
    reason = "MERGE_HEAD missing: the workspace is no longer merging"
    raise GitServiceError(
        409, MERGE_NOT_IN_PROGRESS,
        "the merge is no longer in progress; close the session with abort",
        details={"reason": reason, "merge_id": merge_id, "next_action": "abort",
                 "recovery": "force_cleanup"},
        params={"reason": reason},
        diagnostic=reason,
    )


def _changed_paths(root: Path) -> list[str]:
    """Tracked paths a reset would discard (staged or unstaged), read-only."""
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(["status", "--porcelain", "--untracked-files=no", "-z"], cwd=root)
    if proc.returncode != 0:
        return []
    paths: list[str] = []
    entries = (proc.stdout or "").split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in ("R", "C"):
            i += 1  # the rename/copy source follows as its own NUL field
    return sorted(set(paths))


def _force_cleanup_plan(session: dict, root: Path, target) -> dict:
    """What a force cleanup would do, read-only — the confirmation screen's content."""
    from flowgate.delivery.gate.merge import review as _gs
    context = _gs.db_git.session_context(session)
    exists = root.exists()
    head = _gs._rev_parse(root, "HEAD") if exists else None
    branch_proc = _gs._run_git(["symbolic-ref", "-q", "--short", "HEAD"], cwd=root) if exists else None
    branch = (branch_proc.stdout or "").strip() if branch_proc is not None and branch_proc.returncode == 0 else None
    baseline_head = (context.get("resolver_baseline") or {}).get("base_head")
    unmerged = _gs._unmerged_paths(root) if exists else []
    return {
        "merge_id": int(session["merge_id"]),
        "group_id": session.get("group_id"),
        "workspace": str(root),
        "workspace_exists": exists,
        "target_branch": target.target_branch,
        "checked_out_branch": branch,
        "head": head,
        "baseline_head": baseline_head,
        "head_matches_baseline": (not baseline_head) or baseline_head == head,
        "merge_head": _gs._rev_parse(root, "MERGE_HEAD") if exists else None,
        "unmerged_paths": sorted(unmerged),
        "discarded_paths": _changed_paths(root) if exists else [],
        "abort_failure": context.get("abort_failure"),
        "group_branch_untouched": True,
    }
