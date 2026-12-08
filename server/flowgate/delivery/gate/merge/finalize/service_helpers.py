"""Small Git helpers of the finalize service that import no other finalize module.

Split out of ``service.py``. ``service`` imports these names back, so every one of them stays
importable from ``flowgate.delivery.gate.merge.finalize.service``. This module imports nothing
that imports ``service`` (only the Git command, credential and ref helpers), which keeps it
out of the import cycle that ``service`` is part of.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from flowgate.infra.git.command import git_failure_details
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _is_ancestor, _rev_parse

# git aborts a merge that would clobber an untracked file with:
#   error: The following untracked working tree files would be overwritten by merge:
#           path/one.txt
#           path/two.txt
#   Please move or remove them before you merge.
# ("removed by merge" is the delete-side wording of the same refusal.)
_UNTRACKED_MERGE_RE = re.compile(
    r"untracked working tree files? would be (?:overwritten|removed) by", re.I
)

_TRACKED_MERGE_RE = re.compile(
    r"local changes to the following files would be overwritten by merge", re.I
)


def _group_lock(project_id: str, group_id: str, holder_kind: str):
    """unit 9a (D "group update from base / untracked recover"): the Group's G
    instead of the project mutex, through the Group freeze guard (L 2.10) — a frozen
    Group's source is not merged into or cleaned. Returns (ctx, lock_key); a refusal is
    the old git_busy 409 with the lock manager's reason and blocker. Nothing is queued."""
    from flowgate.infra.git.locks import manager as locks
    ctx = locks.current_context() or locks.new_context("req")
    o = locks.acquire("G", project_id, group_id=group_id, holder_kind=holder_kind, ctx=ctx)
    if o.ok and not o.reentrant:
        o = locks._guard_group_admission(ctx, o.lock_key, project_id, group_id, o)
    if not o.ok:
        raise GitServiceError(409, "git_busy", "another git operation is in progress",
                              details=locks.outcome_details(o))
    return ctx, o.lock_key


def _group_unlock(ctx, lock_key: str) -> None:
    from flowgate.infra.git.locks import manager as locks
    if ctx.find_held(lock_key) is not None:
        locks.release(ctx, lock_key)


def _domains_held(ctx, project_id: str, domains: tuple) -> list:
    """B / R on ``ctx`` in L 2.4 order for one step; the held keys, for ``_domains_release``.
    A refusal releases what was taken and raises the old git_busy 409."""
    from flowgate.infra.git.locks import manager as locks
    held: list = []
    for domain in domains:
        o = locks.acquire(domain, project_id, ctx=ctx,
                          holder_kind="publish" if domain == "R" else "base_mutation")
        if not o.ok:
            _domains_release(ctx, held)
            raise GitServiceError(409, "git_busy", "another git operation is in progress",
                                  details=locks.outcome_details(o))
        held.append(o.lock_key)
    return held


def _domains_release(ctx, held: list) -> None:
    from flowgate.infra.git.locks import manager as locks
    for key in reversed(held):
        if ctx.find_held(key) is not None:
            locks.release(ctx, key)


def _command_error(proc, stage: str, code: str = "git_error",
                   message: str = "Git command failed") -> GitServiceError:
    from flowgate.delivery.gate.merge import review as _gs
    return GitServiceError(500, code, message, details=git_failure_details(proc, stage),
                           diagnostic=_gs._last_line(proc.stderr))


def _attempt_error(exc: BaseException) -> dict:
    """The failed attempt's ``attempt_error``: code + message as before, plus the
    error's details/diagnostic when it has them."""
    error = {
        "code": getattr(exc, "code", None) or type(exc).__name__,
        "message": str(getattr(exc, "message", "") or exc)[:500],
    }
    details = getattr(exc, "details", None)
    if isinstance(details, dict) and details:
        # stored in the session context JSON: never let a non-JSON value mask ``exc``
        error["details"] = json.loads(json.dumps(details, ensure_ascii=False, default=str))
    details = error.get("details") or {}
    error["stage"] = details.get("stage") or "unknown"
    error["cause"] = details.get("cause") or "unknown"
    diagnostic = getattr(exc, "diagnostic", None)
    error["diagnostic"] = (diagnostic if isinstance(diagnostic, str) and diagnostic
                           else error["message"])[:500]
    return error


def _merge_commit_landed(
    base_root: Path, pre_merge_head: Optional[str], branch_tip: Optional[str]
) -> bool:
    """Whether a `merge --no-ff` whose command failed really committed the merge.

    (the review: 0600's merge commit existed 11ms
    before auto-gc held the process past the 30s kill). HEAD merely moving proves
    nothing; it must be a merge commit whose first parent is the base HEAD this
    merge started from and whose second parent is exactly the branch tip it was
    asked to merge. Anything else — including an unreadable repository — is a real
    failure for the caller's existing error path.
    """
    if not pre_merge_head or not branch_tip:
        return False
    head = _rev_parse(base_root, "HEAD")
    if not head or head == pre_merge_head:
        return False
    if _rev_parse(base_root, "HEAD^1") != pre_merge_head:
        return False
    if _rev_parse(base_root, "HEAD^2") != branch_tip:
        return False
    return _is_ancestor(base_root, branch_tip, "HEAD") is True


def _untracked_merge_blockers(stderr: Optional[str]) -> Optional[list[str]]:
    """The untracked paths that made git refuse a merge, or None if that is not
    why it failed.

    None vs [] is load-bearing: the caller only swaps in the dedicated error code
    when this failure was actually identified, so an unrelated git error keeps its
    honest 500 instead of being mislabelled. A recognized header with no parsable
    file lines still returns [] — the diagnosis holds even if the list does not.
    """
    lines = (stderr or "").splitlines()
    found = False
    out: list[str] = []
    for line in lines:
        if not found:
            if _UNTRACKED_MERGE_RE.search(line):
                found = True
            continue
        # git indents the offending paths; the first unindented line ends the block.
        if not line[:1].isspace():
            break
        path = line.strip()
        if path:
            out.append(path)
    return out if found else None


def _tracked_merge_blockers(stderr: Optional[str]) -> Optional[list[str]]:
    """Tracked paths whose local modifications made Git refuse the merge."""
    lines = (stderr or "").splitlines()
    found = False
    out: list[str] = []
    for line in lines:
        if not found:
            if _TRACKED_MERGE_RE.search(line):
                found = True
            continue
        if not line[:1].isspace():
            break
        path = line.strip()
        if path:
            out.append(path)
    return out if found else None
