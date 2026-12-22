"""The slot, the ref names and the plain Git reads and ref writes of the gate publish Git adapter.

Split out of ``git_adapter.py``, which imports every name here back, so
``flowgate.delivery.gate.decisions.publish.git_adapter`` still exports them. This module must not import
``git_adapter``.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.decisions.publish import redact

READ_ERROR = object()
ZERO = "0" * 40
REF_PIN = "refs/flowgate/gate-pin/"
REF_ARCHIVE = "refs/flowgate/gate-archive/"
REF_RECOVERY = "refs/flowgate/gate-recovery/"
ATTEMPT_ACTION = "merge_only"
CONTEXT_KEY = "gate_decision_id"
# (NR): a push-phase remote sync attempt names its decision under its own key, so the decision's
# original merge attempt (``_session_rows``: CONTEXT_KEY) is never confused with a sync attempt and never re-run.
SYNC_CONTEXT_KEY = "gate_sync_decision_id"
(MERGED, CONTAINED, CONFLICT) = ("merged", "contained", "conflict")
# sync_state outcomes besides MERGED / CONFLICT
(SYNC_ABORTED, SYNC_INTERRUPTED, SYNC_UNSETTLED, SYNC_MISSING) = ("aborted", "interrupted", "unsettled", "missing")
# push outcomes
(PUSHED, PUSH_TRANSIENT, PUSH_REJECTED, PUSH_UNKNOWN) = ("pushed", "transient", "rejected", "unknown")


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def _mt():
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    return merge_target


def GitServiceError(*args, **kwargs):  # noqa: N802 — the v0.1 error class, imported late
    from flowgate.infra.git.credentials import GitServiceError as _E
    return _E(*args, **kwargs)


def git_error_type():
    from flowgate.infra.git.credentials import GitServiceError as _E
    return _E


def pin_ref(decision_id: str) -> str:
    return REF_PIN + decision_id


def archive_ref(decision_id: str) -> str:
    return REF_ARCHIVE + decision_id


def applied_ref(decision_id: str) -> str:
    return REF_ARCHIVE + decision_id + "-applied"


def recovery_ref(decision_id: str, part: str = "") -> str:
    return REF_RECOVERY + decision_id + (f"-{part}" if part else "")


def holder_of(job_id: str) -> str:
    return _mt().JOB_HOLDER_PREFIX + job_id


# ── the slot ─────────────────────────────────────────────────────────────────

@dataclass
class Slot:
    project_id: str
    group_id: str
    cfg: dict
    base_root: Path
    wt_path: Path
    group_branch: str

    @property
    def secrets(self) -> tuple:
        return redact.secrets_of(self.cfg)

    def credentials(self) -> dict:
        return {"username": self.cfg.get("username"), "secret": _gs()._load_secret_for(self.cfg) or ""}


def slot_of(group_id: str) -> Slot:
    """finalize's own slot read and entry guard (``_finalize_context``) - a GitServiceError when there is none."""
    cfg, state, project_id, base_root, wt_path = _gs()._finalize_context(group_id)
    return Slot(project_id, group_id, cfg, Path(base_root), Path(wt_path), str(state["branch"]).strip())


def _git(repo: Path, args: list, **kw):
    return _gs()._run_git(args, cwd=repo, **kw)


def rev(repo: Path, ref: str):
    """The exact ref's SHA, None when absent, READ_ERROR when git cannot tell."""
    proc = _git(repo, ["for-each-ref", "--format=%(refname) %(objectname)", ref])
    if proc.returncode != 0:
        return READ_ERROR
    for line in (proc.stdout or "").splitlines():
        name, _, sha = line.strip().partition(" ")
        if name == ref and sha:
            return sha
    return None


def commit_exists(repo: Path, sha: Optional[str]) -> bool:
    if not sha:
        return False
    return _git(repo, ["cat-file", "-e", f"{sha}^{{commit}}"]).returncode == 0


def is_ancestor(repo: Path, ancestor: str, descendant: str) -> Optional[bool]:
    proc = _git(repo, ["merge-base", "--is-ancestor", ancestor, descendant])
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    return None


def covers(repo: Path, basis_sha: Optional[str], head: Optional[str]) -> Optional[bool]:
    """``basis_sha`` is ``head`` or has it as an ancestor (the design: the basis must contain the real HEAD; the other
    direction - an old SHA that is only an ancestor of HEAD - is not enough)."""
    if not basis_sha or not head:
        return False
    if basis_sha == head:
        return True
    if not commit_exists(repo, basis_sha) or not commit_exists(repo, head):
        return None
    return is_ancestor(repo, head, basis_sha)


def create_ref(repo: Path, ref: str, sha: str) -> str:
    """Create ``ref`` at ``sha`` only when it is absent (``update-ref`` with the zero old value). ``created`` /
    ``same`` (already there at this SHA) / ``other`` (there at another SHA) / ``error``. Under M (the caller)."""
    current = rev(repo, ref)
    if current is READ_ERROR:
        return "error"
    if current == sha:
        return "same"
    if current is not None:
        return "other"
    proc = _git(repo, ["update-ref", ref, sha, ZERO])
    _mt().invalidate_check_targets()
    if proc.returncode != 0:
        again = rev(repo, ref)
        return "same" if again == sha else ("other" if again not in (None, READ_ERROR) else "error")
    return "created"


def delete_ref(repo: Path, ref: str, expected: str) -> bool:
    """Delete ``ref`` only while it still points at ``expected`` (CAS)."""
    deleted = _git(repo, ["update-ref", "-d", ref, expected]).returncode == 0
    _mt().invalidate_check_targets()
    return deleted


def uncommitted(wt_path: Path) -> Optional[int]:
    """How many entries of the work tree are not committed (None: unreadable). They are never taken into a gate's
    result (no automatic stage / commit)."""
    if not wt_path.is_dir():
        return None
    proc = _git(wt_path, ["status", "--porcelain", "--untracked-files=all"])
    if proc.returncode != 0:
        return None
    return sum(1 for line in (proc.stdout or "").splitlines() if line.strip())


def commits_between(repo: Path, older: str, newer: str, limit: int = 100) -> Optional[list]:
    """``older..newer`` (newest first, at most ``limit``), None when Git cannot tell."""
    proc = _git(repo, ["rev-list", f"--max-count={int(limit)}", f"{older}..{newer}"])
    if proc.returncode != 0:
        return None
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def commits_excluding(repo: Path, tip: str, excluded: list, limit: int = 100) -> Optional[list]:
    """The commits of ``tip`` not held by any of ``excluded`` (newest first, at most ``limit``), None when Git cannot
    tell (an unknown SHA included)."""
    proc = _git(repo, ["rev-list", f"--max-count={int(limit)}", tip, *[f"^{sha}" for sha in excluded if sha], "--"])
    if proc.returncode != 0:
        return None
    return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]


def merge_of(repo: Path, first: str, second: str, tip: str, limit: int = 100) -> Optional[str]:
    """The newest commit of ``first..tip`` whose parents are exactly ``[first, second]`` (a landed ``--no-ff`` merge
    of ``second`` into ``first``), None when there is none or Git cannot tell. Read only."""
    proc = _git(repo, ["rev-list", "--parents", f"--max-count={int(limit)}", f"{first}..{tip}", "--"])
    if proc.returncode != 0:
        return None
    for line in (proc.stdout or "").splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1:] == [first, second]:
            return fields[0]
    return None


def parents(repo: Path, sha: str) -> Optional[list]:
    """The parent SHAs of commit ``sha`` in order, None when Git cannot tell."""
    proc = _git(repo, ["rev-list", "--parents", "-n", "1", sha])
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    return (proc.stdout or "").split()[1:]
