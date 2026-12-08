"""Changes of a group worktree against its scope floor (moved from ``review``)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_READ_TIMEOUT_SEC, GitServiceError, SRC_ROOT_DIR_MISSING, SRC_ROOT_ERROR, SRC_ROOT_WORKTREE, _log,
    _parse_name_status_manifest, _run_git, db_git, resolve_scope_floor,
)
from flowgate.delivery.gate.merge.review_source_root import (
    effective_src_root_ex,
)


def collect_scope_changes(project_id: str, group_id: str) -> dict:
    """Every path this group actually changed, seen from its OWN worktree.

    Deliberately NOT ``read_group_changes``. That one resolves the tree through
    ``src_root(project_name, branch)`` and only checks that the directory exists,
    and it looks at committed/tracked changes alone. For the work-scope check both gaps are
    fatal: a group whose worktree is missing must NOT silently be measured against
    the base checkout (that is the very accident this feature exists to catch), and
    a brand-new file that was never ``git add``-ed is the most ordinary shape of
    real work there is — missing it would produce a bogus TRV-003 on an honest
    report. So this resolves strictly via ``effective_src_root_ex`` (no main
    fallback) and unions three sources:

      * merge-base..worktree diff — committed + staged + unstaged tracked changes
      * ``ls-files --others`` — untracked new files
      * renames resolved to the NEW path only (the design: "for a rename, record only
        the path after the rename"), hence ``-M`` instead of ``--no-renames``

    Returns ``{"available": bool, "reason": str, "worktree": str|None,
    "branch": str|None, "paths": [str], "entries": [dict]}``. ``entries`` carries one
    manifest row per path in ``paths``: ``{"path", "status", "old_path"}``, where
    ``status`` is one of ``A``/``M``/``D``/``R`` (falling back to ``M`` — best-effort,
    still content-changed — for a git status letter this check does not otherwise
    recognise) and ``old_path`` is set only for a rename. A path is never omitted from
    ``entries`` just because its status could not be classified precisely (the earlier implementation —
    reviewers need per-file status, not just a bare path list). Never raises: an
    unavailable worktree or a failing git call is a *result* (``available=False`` +
    reason), because the caller must turn that into TRV-006 rather than a 500 on
    someone's TR. Exclusion rules are NOT applied here — tr_scope_service owns them so
    the same filter runs over the reported list too.
    """
    result: dict = {
        "available": False, "reason": SRC_ROOT_ERROR,
        "worktree": None, "branch": None, "paths": [], "entries": [],
        "work_base_ref": None, "scope_base_sha": None, "work_base_error": None,
    }
    wt_path, reason = effective_src_root_ex(project_id, group_id)
    result["reason"] = reason
    if wt_path is None:
        return result
    result["worktree"] = str(wt_path)
    try:
        state = db_git.get_state(group_id) or {}
        result["branch"] = (state.get("branch") or "").strip() or None
        cfg = db_git.get_config(project_id) or {}
        # #1: this group's own effective work base (groups.work_base_ref when
        # pinned, else the project default), never the project-wide base_branch -- the
        # recorded floor below (0665) is resolved against exactly that work base.

        # (W1): the floor is the group's RECORDED
        # work-base commit (fork SHA, or the last update's absorbed source SHA).
        # The project base_branch says nothing about where THIS group started, and
        # a work-base branch NAME's current tip says nothing about what an update
        # absorbed.  An unverified/diverged floor is reported, never substituted.
        try:
            floor = resolve_scope_floor(project_id, group_id, wt_path, state=state, config=cfg)
        except GitServiceError as exc:
            result["reason"] = exc.code
            result["work_base_error"] = {"code": exc.code, "details": exc.details}
            return result
        merge_base = floor["floor_sha"]
        result["work_base_ref"] = floor["work_base_ref"]
        result["scope_base_sha"] = merge_base
        if not merge_base:
            # No merge base (unrelated histories / missing base branch) — the
            # committed half cannot be computed. Working-tree state alone would be
            # a partial answer that reads as "you reported files you never changed",
            # so refuse the whole measurement instead of half of it.
            result["reason"] = SRC_ROOT_ERROR
            return result
        entries_by_path = _scope_entries(wt_path, merge_base)
        if entries_by_path is None:
            result["reason"] = SRC_ROOT_ERROR
            return result

        result["available"] = True
        result["reason"] = SRC_ROOT_WORKTREE
        result["paths"] = sorted(entries_by_path)
        result["entries"] = [entries_by_path[path] for path in sorted(entries_by_path)]
        return result
    except Exception:  # noqa: BLE001 — a verification helper must never 500 a TR
        _log.warning("collect_scope_changes failed for %s", group_id, exc_info=True)
        result["available"] = False
        result["reason"] = SRC_ROOT_ERROR
        return result


def _scope_entries(wt_path: Path, merge_base: str) -> Optional[dict]:
    """``merge_base..worktree`` diff (``-M``, renames to the NEW path) ∪ untracked files, keyed by path.

    The measurement ``collect_scope_changes`` and ``collect_scope_changes_at`` share: ``None`` when
    either git call fails, so a half-measured tree is never returned as an answer.
    """
    entries_by_path: dict[str, dict] = {}
    diff_proc = _run_git(
        ["diff", "--name-status", "-M", "-z", merge_base, "--"],
        cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        return None
    for entry in _parse_name_status_manifest(diff_proc.stdout or ""):
        entries_by_path[entry["path"]] = entry

    others = _run_git(
        ["ls-files", "--others", "--exclude-standard", "-z"],
        cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if others.returncode != 0:
        return None
    for path in (others.stdout or "").split("\0"):
        if path and path not in entries_by_path:
            # A never-added file deletes nothing and was never renamed from anywhere.
            entries_by_path[path] = {"path": path, "status": "A", "old_path": None}
    return entries_by_path


def collect_scope_changes_at(root, base_sha: Optional[str]) -> dict:
    """``collect_scope_changes`` measured on an EXPLICIT tree from an EXPLICIT floor.

    A Graph attempt token writes into its own attempt worktree, which only reaches the group
    branch after approval, so measuring the group worktree reported every honest declaration as
    TRV-003. The caller hands in the attempt's validated root and its ``input_commit``; this does
    not look up the group, its worktree or its recorded floor, and never substitutes either.
    Same result shape and the same diff/untracked union as ``collect_scope_changes``
    (``work_base_ref`` stays None: the floor is the attempt's input, not a group work base).
    Never raises — a missing tree or floor, or a failing git call, is ``available=False``.
    """
    result: dict = {
        "available": False, "reason": SRC_ROOT_ERROR,
        "worktree": None, "branch": None, "paths": [], "entries": [],
        "work_base_ref": None, "scope_base_sha": None, "work_base_error": None,
    }
    if not root or not base_sha:
        return result
    try:
        wt_path = Path(root)
        if not wt_path.is_dir():
            result["reason"] = SRC_ROOT_DIR_MISSING
            return result
        result["worktree"] = str(wt_path)
        floor = _run_git(
            ["rev-parse", "--verify", "--quiet", f"{base_sha}^{{commit}}"],
            cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC,
        )
        if floor.returncode != 0:
            return result
        branch = _run_git(["symbolic-ref", "--short", "HEAD"], cwd=wt_path, timeout=GIT_READ_TIMEOUT_SEC)
        if branch.returncode == 0:
            result["branch"] = (branch.stdout or "").strip() or None
        result["scope_base_sha"] = base_sha
        entries_by_path = _scope_entries(wt_path, base_sha)
        if entries_by_path is None:
            return result
        result["available"] = True
        result["reason"] = SRC_ROOT_WORKTREE
        result["paths"] = sorted(entries_by_path)
        result["entries"] = [entries_by_path[path] for path in sorted(entries_by_path)]
        return result
    except Exception:  # noqa: BLE001 — a verification helper must never 500 a TR
        _log.warning("collect_scope_changes_at failed for %s", root, exc_info=True)
        result["available"] = False
        result["reason"] = SRC_ROOT_ERROR
        return result
