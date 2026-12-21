"""TR commit history edits run inside an open cancel session: removing a TR-only HEAD suffix,
reverting and reapplying one TR commit, and restoring the worktree after a failed revert.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC


def uncommit_tr_suffix(session: dict, target_shas: Sequence[str]) -> dict:
    """Remove an exact TR-only HEAD suffix while preserving its tree delta unstaged.

    The validation and reset run under the cancel session's project lock.  Every target
    must equal the current first-parent suffix in the supplied newest-first order; an
    unknown/manual or non-target commit therefore fails closed before history moves.
    """
    from flowgate.delivery.gate.merge import review as _gs
    wt_path = session["wt_path"]
    expected = [str(sha or "").strip() for sha in target_shas]
    if not expected or any(not sha for sha in expected):
        return {"kind": "blocked", "sub": "unsafe_suffix", "before": None}

    head_proc = _gs._run_git(
        ["rev-parse", "HEAD"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    before = (head_proc.stdout or "").strip()
    if head_proc.returncode != 0 or not before:
        return {"kind": "blocked", "sub": "unsafe_suffix", "before": before or None}

    cursor = before
    for sha in expected:
        if cursor != sha:
            return {"kind": "blocked", "sub": "unsafe_suffix", "before": before}
        parent_proc = _gs._run_git(
            ["rev-parse", f"{cursor}^"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
        )
        cursor = (parent_proc.stdout or "").strip()
        if parent_proc.returncode != 0 or not cursor:
            return {"kind": "blocked", "sub": "unsafe_suffix", "before": before}

    reset = _gs._run_git(["reset", "--mixed", cursor], cwd=wt_path)
    if reset.returncode != 0:
        return {"kind": "blocked", "sub": "reset_failed", "before": before}

    after_proc = _gs._run_git(
        ["rev-parse", "HEAD"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    after = (after_proc.stdout or "").strip()
    if after_proc.returncode != 0 or after != cursor:
        return {"kind": "blocked", "sub": "reset_failed", "before": before}
    return {"kind": "ok", "before": before, "head": after}


def revert_tr_commit(session: dict, *, commit_sha: str, subject: str, body: str,
                     mainline: Optional[int] = None) -> dict:
    """Lay one revert commit on top of the worktree. One TR, one commit.

    ``mainline``: a merge commit is reverted against that parent (``-m``) — the Graph Time Machine reverts
    an attempt's integration merge against its first parent. None keeps the single-parent revert of every TR commit.

    Returns ``{"kind": "ok"|"empty"|"blocked", "commit": <full 40-char sha>|None,
    "sub": str|None}``. The ledger stores the full hash (DB0008 §4-3); the 7-character
    form is cut where a screen reads it, never on the way in.

    ``--no-commit`` then our own ``commit``: the subject, the body trailer and the
    commit identity have to match the rest of FlowGate's commits, and ``git revert``'s
    self-generated message follows none of those rules. Reverts are never batched — one
    revert commit per TR is what lets the ledger point at them one to one.
    """
    return _revert_one(session, commit_sha=commit_sha, subject=subject, body=body, mainline=mainline)


def reapply_tr_commit(session: dict, *, cancel_commit: str, subject: str, body: str) -> dict:
    """Peel one cancel commit back off — the forward restore's git step.

    A reapply IS a revert: reverting the revert is what puts the original TR's source
    back, and it is the only form that keeps the rewind itself visible in the log
. So this is deliberately a two-line wrapper over the same helper
    :func:`revert_tr_commit` uses rather than a second copy of the procedure —
    ``--no-commit``, the empty check, our own message, the same three ``kind`` values.
    A copy would drift the moment one of the two learns something, and a clean automatic
    merge is perfectly happy to keep both (see [[clean-automerge-can-shadow-duplicate-defs]]).

    ``cancel_commit`` is the cancel commit's sha, not the original TR commit's: what is
    being undone here is the cancel.
    """
    return _revert_one(session, commit_sha=cancel_commit, subject=subject, body=body)


def _revert_one(session: dict, *, commit_sha: str, subject: str, body: str,
                mainline: Optional[int] = None) -> dict:
    """The shared body of :func:`revert_tr_commit` and :func:`reapply_tr_commit`."""
    from flowgate.delivery.gate.merge import review as _gs
    wt_path: Path = session["wt_path"]
    parent = ["-m", str(int(mainline))] if mainline else []
    proc = _gs._run_git(
        ["revert", "--no-commit", "--no-edit", *parent, commit_sha],
        cwd=wt_path, timeout=GIT_LOCAL_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        # Conflict, failed application and timeout are one outcome here on purpose:
        # the person's next move is identical in all three (closed the set),
        # and the difference is kept in the ledger's attempt log, not in the response.
        sub = "timeout" if "timeout_expired" in (proc.stderr or "") else "revert_conflict"
        return {"kind": "blocked", "commit": None, "sub": sub}
    staged = _gs._run_git(["diff", "--cached", "--quiet"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if staged.returncode == 0:
        # Nothing to undo — the same content was already reverted by another route.
        # An empty commit would be noise in the history for a no-op.
        return {"kind": "empty", "commit": None, "sub": "empty_revert"}
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "commit", "-m", subject, "-m", body],
        cwd=wt_path, author_env=session.get("author_env"), timeout=GIT_LOCAL_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        return {"kind": "blocked", "commit": None, "sub": "commit_failed"}
    head = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    full = (head.stdout or "").strip() or None
    return {"kind": "ok", "commit": full, "sub": None}


def restore_after_failed_revert(session: dict) -> None:
    """Put the worktree back the way the failed revert found it.

    ``git clean`` is NOT called and never will be on this path — 0382 is what happens
    when a git command that deletes untracked files sits in an automatic flow. Return
    codes are ignored: the outcome is already ``blocked`` and the loop stops here.

    this is no longer what a CONFLICT does. A conflict now becomes a session
    (:func:`open_tr_conflict_session`) so a person or an AI can still see it; this
    stays as the fallback for the failures nobody can resolve by editing a file — a
    timeout, a commit that would not run, a session row that could not be written —
    and as the body of the explicit [give up] press (:func:`abort_tr_conflict`).
    Destroying the evidence was never wrong; being the only option was.
    """
    from flowgate.delivery.gate.merge import review as _gs
    wt_path: Path = session["wt_path"]
    _gs._run_git(["revert", "--quit"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    _gs._run_git(["reset", "--hard", "HEAD"], cwd=wt_path, timeout=GIT_LOCAL_TIMEOUT_SEC)
