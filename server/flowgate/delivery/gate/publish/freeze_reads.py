"""The approval freeze's names and results, its job record helpers and its reads of the Group's repository (refs,
commits, lock files).

Split out of ``approval_freeze.py``, which imports every name here back, so
``flowgate.delivery.gate.publish.approval_freeze`` still exports them. ``approval_freeze`` is on an import-time
cycle: this module must not import it, and its module-level imports must not lead back into that cycle either
(the merge review module is imported inside the functions that use it, as before the split).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.infra.git import lockfile
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC

KIND = "final_approval_publish"
PIN_PREFIX = "refs/flowgate/approval-pin/"
FREEZE_TRAILER = "FlowGate-Freeze"
DOC_TRAILER = "FlowGate-Doc"
APPROVAL_ACTIONS = ("merge", "merge_only", "push", "commit_push")


# ── results ──────────────────────────────────────────────────────────────────

FROZEN = "frozen"
QUEUED = "queued"                 # freeze_wait (freeze retry or release retry)
RECOVERY = "recovery"
RELEASED = "released"             # terminal (failed / cancelled) with the claim cleared

REQUEST = "request"
JOB = "job"

_FREEZING = frozenset(("freezing",))
_LEASE_CLEARED = {"lease_owner": None, "lease_token": None, "lease_until": None}
_READ_ERROR = object()

F1, F2, F3, F4, F5 = 1, 2, 3, 4, 5


class _Permanent(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _ClaimTaken(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── job record helpers ───────────────────────────────────────────────────────

def _json(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def freeze_record(job: dict) -> dict:
    return _json(job.get("freeze_record"))


def recorded_pin_sha(job: dict) -> Optional[str]:
    """L 2.22.3: the only pin value this job could have made — frozen_sha after F5,
    otherwise the F3 record (empty before F3: no pin of this job can exist)."""
    return job.get("frozen_sha") or freeze_record(job).get("sha") or None


def _payload(job: dict) -> dict:
    return _json(job.get("payload"))


# ── the Group's repository (F reads run under G) ─────────────────────────────

@dataclass
class _Group:
    project_id: str
    group_id: str
    branch: str
    wt_path: Path
    cfg: dict


def _group_of(job: dict) -> _Group:
    from flowgate.delivery.gate.merge import review as _gs
    project_id, group_id = job["project_id"], job.get("group_id")
    if not group_id:
        raise _Permanent("group_missing")
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if cfg is None or not cfg.get("enabled") or state is None or not state.get("worktree_registered"):
        raise _Permanent("git_not_active")
    branch = (state.get("branch") or "").strip()
    project_name = _gs._project_name(project_id)
    if not branch or not project_name:
        raise _Permanent("group_branch_missing")
    wt_path = _gs.src_root(project_name, branch)
    if not wt_path.is_dir():
        raise _Permanent("group_worktree_missing")
    return _Group(project_id, group_id, branch, wt_path, cfg)


def _refs_repo(project_id: str) -> Optional[Path]:
    """Any checkout of the project reads the common refs; the base checkout outlives
    every Group worktree, so pin release and the orphan sweep use it."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs.db_git.get_config(project_id)
    project_name = _gs._project_name(project_id)
    if cfg is None or not project_name:
        return None
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    root = _gs.src_root(project_name, base_branch)
    return root if (root / ".git").exists() else None


def _git(repo: Path, args: list, timeout: int = GIT_LOCAL_TIMEOUT_SEC):
    from flowgate.delivery.gate.merge import review as _gs
    return _gs._run_git(args, cwd=repo, timeout=timeout)


def _rev(repo: Path, rev: str) -> Optional[str]:
    proc = _git(repo, ["rev-parse", "--verify", "--quiet", rev])
    out = (proc.stdout or "").strip()
    return out if proc.returncode == 0 and out else None


def _branch_head(g: _Group) -> Optional[str]:
    return _rev(g.wt_path, f"refs/heads/{g.branch}^{{commit}}")


def _tree_of(repo: Path, sha: str) -> Optional[str]:
    return _rev(repo, f"{sha}^{{tree}}")


def _parents(repo: Path, sha: str) -> Optional[list]:
    proc = _git(repo, ["rev-list", "--parents", "-n", "1", sha])
    if proc.returncode != 0:
        return None
    parts = (proc.stdout or "").split()
    return parts[1:] if parts and parts[0] == sha else None


def _freeze_trailer(repo: Path, sha: str) -> Optional[str]:
    """Value of FlowGate-Freeze in the last paragraph of the commit message (L 2.22.2)."""
    proc = _git(repo, ["show", "-s", "--format=%B", sha])
    if proc.returncode != 0:
        return None
    paragraphs = [p for p in (proc.stdout or "").strip().replace("\r\n", "\n").split("\n\n") if p.strip()]
    if not paragraphs:
        return None
    for line in paragraphs[-1].split("\n"):
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() == FREEZE_TRAILER.lower():
            return value.strip()
    return None


def _read_pin(repo: Path, name: str):
    """sha, None (no such ref) or _READ_ERROR."""
    proc = _git(repo, ["for-each-ref", "--format=%(objectname)", name])
    if proc.returncode != 0:
        return _READ_ERROR
    lines = [x.strip() for x in (proc.stdout or "").splitlines() if x.strip()]
    return lines[0] if lines else None


def _worktree_identity(g: _Group) -> dict:
    proc = _git(g.wt_path, ["rev-parse", "--absolute-git-dir"])
    return {"path": str(g.wt_path), "gitdir": (proc.stdout or "").strip() if proc.returncode == 0 else None}


def _group_lockfiles(g: _Group) -> list:
    """L 2.21.1 G rows: the worktree's index.lock / HEAD.lock and the branch ref lock."""
    proc = _git(g.wt_path, ["rev-parse", "--git-dir", "--git-common-dir"])
    lines = [x.strip() for x in (proc.stdout or "").splitlines() if x.strip()]
    if proc.returncode != 0 or len(lines) < 2:
        raise RuntimeError("lockfile_check_failed")
    gitdir, common = (Path(x) if Path(x).is_absolute() else g.wt_path / x for x in lines[:2])
    paths = [gitdir / "index.lock", gitdir / "HEAD.lock",
             common / "refs" / "heads" / (g.branch + ".lock")]
    return [p for p in paths if p.exists()]


GONE = "gone"
WAIT = "wait"
UNCONFIRMED = "unconfirmed"


def handle_lockfile(path: Path, checkout: Optional[Path] = None) -> str:
    """L 2.21.2 with the shared rule of ``infra.git.lockfile`` (module docstring): GONE (absent, or
    stale and removed now), WAIT or UNCONFIRMED. ``checkout`` is the Group worktree the lock belongs
    to; without it nothing is removed."""
    verdict = lockfile.clear(path, checkout, command="approval_freeze")
    if verdict.kind in (lockfile.GONE, lockfile.STALE):
        return GONE
    return UNCONFIRMED if verdict.kind == lockfile.UNCONFIRMED else WAIT


def _lockfile_in(stderr: Optional[str]) -> Optional[Path]:
    return lockfile.lockfile_in(stderr)
