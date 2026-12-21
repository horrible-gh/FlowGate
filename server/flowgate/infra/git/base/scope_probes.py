"""Small Git probes behind the group change-scope floor, and the check failure they raise.

Moved out of ``scope`` unchanged; ``scope`` imports these names back, so
``from flowgate.infra.git.base.scope import FloorCheckFailed`` keeps working.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

_CHECK_TIMEOUT_SEC = 15


class FloorCheckFailed(Exception):
    def __init__(self, reason: str, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


# ── small Git probes ─────────────────────────────────────────────────────────

def _git(cwd: Path, args: list[str]):
    from flowgate.delivery.gate.merge import review as _gs
    return _gs._run_git(args, cwd=cwd, timeout=_CHECK_TIMEOUT_SEC)


def rev_commit(cwd: Path, rev: Optional[str]) -> Optional[str]:
    """Full SHA of ``rev`` when it names an existing commit, else None."""
    if not rev:
        return None
    proc = _git(cwd, ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
    sha = (proc.stdout or "").strip()
    return sha if proc.returncode == 0 and sha else None


def is_ancestor(cwd: Path, ancestor: str, descendant: str) -> bool:
    """``git merge-base --is-ancestor``; an error is a failed check, not a pass."""
    proc = _git(cwd, ["merge-base", "--is-ancestor", ancestor, descendant])
    if proc.returncode not in (0, 1):
        raise FloorCheckFailed("git_error", diagnostic=(proc.stderr or "").strip()[:200])
    return proc.returncode == 0


def work_base_history_refs(cwd: Path, work_base_ref: str) -> list[str]:
    """The work-base refs that currently exist (local first, then origin)."""
    from flowgate.delivery.gate.merge import review as _gs
    refs = [f"refs/heads/{work_base_ref}", f"refs/remotes/origin/{work_base_ref}"]
    return [ref for ref in refs if _gs._ref_exists(cwd, ref)]


def _group_deliveries(cwd: Path, base_sha: str, floor: str, head_sha: str) -> list[str]:
    """Group tips the work base absorbed by merging this group's own branch.

    A ``Merge branch '<group>' into '<work base>'`` (Git run up to merge/push) leaves
    the group's ledger commits inside every later work-base tip.  Such commits are
    work-base history, not pending group work, so they must not make the next
    update's floor fail rule 6.  "Own branch" is the group's first-parent chain
    since its fork: after an update every work-base merge is reachable from HEAD,
    but only the group's own tips sit on that chain, so another group's delivery
    never counts.  Returns the second parents of first-parent merges on
    ``base_sha..floor`` that are on that chain.
    """
    own = _git(cwd, ["rev-list", "--first-parent", head_sha, f"^{base_sha}"])
    if own.returncode != 0:
        raise FloorCheckFailed("git_error", diagnostic=(own.stderr or "").strip()[:200])
    own_chain = set((own.stdout or "").split())
    if not own_chain:
        return []
    merges = _git(cwd, ["rev-list", "--first-parent", "--merges", "--parents", f"{base_sha}..{floor}"])
    if merges.returncode != 0:
        raise FloorCheckFailed("git_error", diagnostic=(merges.stderr or "").strip()[:200])
    tips: list[str] = []
    for line in (merges.stdout or "").splitlines():
        parents = line.split()[2:]
        tips.extend(p for p in parents if p in own_chain and p not in tips)
    return tips


def _ledger_shas(rows: list[dict]) -> list[str]:
    shas: list[str] = []
    for row in rows:
        for key in ("commit_sha", "cancel_commit"):
            sha = str(row.get(key) or "").strip()
            if sha and sha not in shas:
                shas.append(sha)
    return shas


# ── integrity rules ──────────────────────────────────────────────────────────
