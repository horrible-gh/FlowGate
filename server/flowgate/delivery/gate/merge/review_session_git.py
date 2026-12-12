"""Git commands run for a merge session, the server's merge abort and its failure record (moved from ``review``)."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, _log, _run_git, _scrub, current_instance_id, db_git, now_iso,
)


def _run_session_git(
    merge_id: Optional[int], context: Optional[dict], operation: str, reason: str,
    args: list[str], **kwargs,
) -> subprocess.CompletedProcess:
    """Audit a session's existing ref-changing call under the caller's lock.

    Keep this context object in sync so the caller's later whole-JSON write
    retains the audit. No argv/credentials or extra Git probes are kept.
    Exceptions retain a null result instead of inventing a subprocess exit code.

    a FAILED local command (non-zero exit) also keeps git's
    own reason — one stderr line chosen by ``_git_reason_line``, credential-scrubbed and
    capped — as ``stderr_tail``.
    Every entry also keeps ``duration_ms``: the wall time of the git command alone (the
    claim fences and the audit write around it are not counted), also when it raised.
    merge 457's abort failed five times and nothing anywhere said why; a successful
    command still keeps no output. A network command (push/fetch/pull/ls-remote/clone,
    or any call carrying a configured ``secret``) keeps none either: its stderr can hold
    a credential only the caller's configured secret can mask, and its scrubbed reason
    already lives in ``last_error.detail``.

    (review rej_01M6ZWFPF1E6JE2M): when this thread processes the session under
    its claim, the claim is fenced before the command and again after it, before the audit
    write — a lease that ran out during a slow fetch/push (and was taken over) stops here
    with ``session_claim.ClaimLost``; nothing of this processor is written afterwards.
    """
    if merge_id is None:
        return _run_git(args, **kwargs)
    _session_claim_require(merge_id, f"git_{reason}")
    if context is None:
        context = db_git.session_context(db_git.get_session(merge_id))
    entry = {"operation": operation, "reason": reason, "at": now_iso(),
             "instance_id": current_instance_id(), "returncode": None,
             "status": "exception", "duration_ms": None}
    started = time.monotonic()
    try:
        try:
            proc = _run_git(args, **kwargs)
        finally:
            entry["duration_ms"] = int((time.monotonic() - started) * 1000)
        entry.update(returncode=proc.returncode, status="completed")
        if proc.returncode and _audit_keeps_stderr(operation, args, kwargs):
            entry["stderr_tail"] = _git_reason_line(proc.stderr)
        return proc
    finally:
        _session_claim_require(merge_id, f"after_{reason}")
        context["ref_operations"] = [*(context.get("ref_operations") or []), entry][-20:]
        db_git.set_session_context(merge_id, context)
# Git subcommands that talk to a remote — their stderr may carry credentials.
_NETWORK_GIT_COMMANDS = frozenset({"push", "fetch", "pull", "ls-remote", "clone"})


def _git_subcommand(args: list[str]) -> Optional[str]:
    """The git subcommand of ``args`` (skipping ``-c k=v`` / ``-C dir`` and other options)."""
    it = iter(args or [])
    for arg in it:
        if arg in ("-c", "-C"):
            next(it, None)
            continue
        if not arg.startswith("-"):
            return arg
    return None


def _audit_keeps_stderr(operation: str, args: list[str], kwargs: dict) -> bool:
    """whether a failed session command's audit entry may keep
    git's reason — local commands only (see :func:`_run_session_git`)."""
    if kwargs.get("secret"):
        return False
    return (operation not in _NETWORK_GIT_COMMANDS
            and _git_subcommand(args) not in _NETWORK_GIT_COMMANDS)
# ── the earlier change the earlier implementation: the one way the server aborts a merge ─────────────
#
# merge 457 (0036 → feature/v0.2.0): `git merge --abort` exited 128 five times with
# "Entry '<path>' not uptodate. Cannot merge." although nothing was modified — a staged
# file had been rewritten with identical bytes, so only the index stat cache was stale
# (`git update-index -q --refresh` alone let the next abort succeed). Every server abort
# now refreshes the stat cache first and hands back git's one-line reason.

GIT_REASON_MAX_CHARS = 300


def _git_reason_line(stderr: Optional[str]) -> str:
    """git's own reason for a failure as one display-safe line, credential-scrubbed and
    capped at ``GIT_REASON_MAX_CHARS``: the first ``error:`` line, else the first
    ``fatal:`` line, else the last non-empty line. The literal last line is often advice
    ("…remove the file manually to continue.") or a consequence ("fatal: Could not reset
    index file to revision 'HEAD'.") while the cause sits above it — 457's was
    "error: Entry '<path>' not uptodate. Cannot merge."."""
    lines = [line.strip() for line in _scrub(stderr or "").splitlines() if line.strip()]
    chosen = (
        next((line for line in lines if line.lower().startswith("error:")), None)
        or next((line for line in lines if line.lower().startswith("fatal:")), None)
        or (lines[-1] if lines else "")
    )
    return chosen[:GIT_REASON_MAX_CHARS] or "git command failed"


class MergeAbortResult(subprocess.CompletedProcess):
    """``git merge --abort``'s CompletedProcess plus what callers report: ``reason`` (git's
    last stderr line, None on success) and ``refresh_returncode`` (the preceding
    ``update-index -q --refresh``; None when it could not run). Callers that only read
    ``returncode``/``stderr`` keep working unchanged."""

    def __init__(self, proc, *, refresh_returncode: Optional[int]):
        returncode = getattr(proc, "returncode", None)
        super().__init__(
            getattr(proc, "args", ["git", "merge", "--abort"]),
            -1 if returncode is None else returncode,
            getattr(proc, "stdout", "") or "",
            getattr(proc, "stderr", "") or "",
        )
        self.refresh_returncode = refresh_returncode
        self.reason = None if self.returncode == 0 else _git_reason_line(self.stderr)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def _abort_merge(
    root: Path, *, merge_id: Optional[int] = None, context: Optional[dict] = None,
    reason: str = "merge_abort", operation: str = "merge",
    timeout: int = GIT_LOCAL_TIMEOUT_SEC,
) -> MergeAbortResult:
    """Refresh the index stat cache, then ``git merge --abort`` in ``root``.

    ``update-index -q --refresh`` only re-reads file stats (content-neutral); its failure
    — e.g. exit 1 for the unmerged entries every conflicted merge has — never blocks the
    abort. With ``merge_id`` the abort goes through :func:`_run_session_git` (claim fence +
    ``ref_operations`` audit with ``stderr_tail``); without it, a plain ``_run_git``. A
    failure is also written to the file log with git's reason."""
    refresh_returncode: Optional[int] = None
    try:
        refresh = _run_git(["update-index", "-q", "--refresh"], cwd=root, timeout=timeout)
        refresh_returncode = getattr(refresh, "returncode", None)
    except Exception:
        _log.warning("index refresh before merge --abort failed in %s", root, exc_info=True)
    if merge_id is not None:
        proc = _run_session_git(merge_id, context, operation, reason,
                                ["merge", "--abort"], cwd=root, timeout=timeout)
    else:
        proc = _run_git(["merge", "--abort"], cwd=root, timeout=timeout)
    result = MergeAbortResult(proc, refresh_returncode=refresh_returncode)
    if not result.ok:
        _log.warning("merge --abort failed in %s (merge %s, %s, exit %s): %s",
                     root, merge_id, reason, result.returncode, result.reason)
    return result


def _record_abort_failure(merge_id: int, trigger: str, result) -> Optional[dict]:
    """Mark an open session "Cleanup failed" with git's reason (``context["abort_failure"]``) so
    the conflict list, the administrator list and the force-cleanup preview can show it.
    Re-reads the context first (the audit write above changed it). Best-effort."""
    record = {
        "trigger": trigger,
        "reason": getattr(result, "reason", None) or _git_reason_line(getattr(result, "stderr", "")),
        "returncode": getattr(result, "returncode", None),
        "at": now_iso(),
        "instance_id": current_instance_id(),
    }
    try:
        session = db_git.get_session(int(merge_id))
        if session is None or session.get("status") != "open":
            return None
        context = db_git.session_context(session)
        history = list(context.get("abort_failure_history") or [])
        if context.get("abort_failure"):
            history.append(context["abort_failure"])
        context["abort_failure_history"] = history[-10:]
        context["abort_failure"] = record
        db_git.set_session_context(int(merge_id), context)
    except Exception:
        _log.warning("abort failure could not be recorded on merge %s", merge_id, exc_info=True)
    return record


def _session_claim_require(merge_id: int, step: str) -> None:
    """fence the session claim this thread holds for ``merge_id`` (no claim held:
    nothing to fence). Raises ``session_claim.ClaimLost`` when it is no longer valid."""
    from flowgate.delivery.gate.merge import session_claim as _session_claim
    _session_claim.require(int(merge_id), step)
