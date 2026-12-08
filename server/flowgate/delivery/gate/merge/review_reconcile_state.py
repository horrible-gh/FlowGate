"""Reconcile run state, schedule helpers and the person-wait states of a merge review (moved from ``review``)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, RECONCILE_KIND_AUTH_REQUIRED, RECONCILE_KIND_LOCAL_STATE_MISMATCH,
    RECONCILE_KIND_RETRY_EXHAUSTED, REVIEW_STATE_RECONCILING, _load_secret_for, _run_git, _scrub,
    current_instance_id, db_git, now_iso, preserve, reconcile_plan,
)


def _seconds_from_now_iso(seconds: float) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _iso_is_due(value: Optional[str]) -> bool:
    if not value:
        return False
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) >= dt
    except Exception:
        return False


# ── the earlier implementation: reconcile state machine executor ───────────────────────────────
# Every helper below runs under the session lock reconcile_push_session holds and only
# performs what reconcile_plan.decide() decided. Ref/HEAD/remote moves go through
# _run_session_git (audit); reads go through _run_git.

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


def _is_sha40(value) -> bool:
    return isinstance(value, str) and bool(_SHA40_RE.match(value))


def _reconcile_claim_ok(merge_id: int, step: str) -> bool:
    """renew + fence the session claim right before a reconcile write."""
    from flowgate.delivery.gate.merge import session_claim as _session_claim
    return _session_claim.check(merge_id, step)


def _reconcile_claim_lost(step: str) -> dict:
    """The claim was lost (lease expired and taken over): nothing is written or moved."""
    return {"ok": True, "result": {"status": "claim_lost", "stage": step}}


class _ReconcileRun:
    """The facts of one reconcile cycle (the session row's live context included)."""

    def __init__(self, **values):
        self.__dict__.update(values)
        self.secret: Optional[str] = None
        self.probe: Optional[dict] = None
        self.fetched: Optional[dict] = None
        self.local: dict = {}


def _reconcile_detail(stderr: Optional[str], secret: Optional[str] = None) -> str:
    """rule: scrubbed, last useful line, at most 300 characters."""
    text = _scrub(stderr or "", secret)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return (lines[-1] if lines else "git command failed")[:300]


def _reconcile_secret(run: _ReconcileRun) -> str:
    if run.secret is None:
        run.secret = _load_secret_for(run.cfg) or ""
    return run.secret


def _prior_push_error(context: dict) -> Optional[dict]:
    """rule: a ``push_remote_unknown`` that was there before (directly, or already
    carried by an earlier failure) moves under ``prior_push_error`` verbatim."""
    prior = context.get("last_error")
    if isinstance(prior, dict):
        if prior.get("code") == "push_remote_unknown":
            return prior
        if isinstance(prior.get("prior_push_error"), dict):
            return prior["prior_push_error"]
    return None


def _enter_user_intervention(merge_id: int, context: dict, kind: str, error: dict) -> dict:
    """§3.1: park the session for a person — ``reconciling``, no schedule, the commit,
    the preservation, the local HEAD and the approval intent all kept as they are."""
    if "prior_push_error" not in error:
        prior = _prior_push_error(context)
        if prior is not None:
            error["prior_push_error"] = prior
    context["last_error"] = error
    context["review_state"] = REVIEW_STATE_RECONCILING
    context["reconciliation_kind"] = kind
    context["reconcile_next_at"] = None
    db_git.set_session_context(merge_id, context)
    return {"ok": True, "result": {
        "status": "user_intervention_required", "review_state": REVIEW_STATE_RECONCILING,
        "reconciliation_kind": kind, "error": error.get("code"),
    }}


def _enter_local_mismatch(run: _ReconcileRun, reason: str, facts: dict) -> dict:
    error = {"code": "reconcile_local_state_mismatch", "reason": reason}
    for key in ("expected_head", "observed_head", "merge_head_present", "clean", "target",
                "returncode", "publish_lease"):
        if key in facts:
            error[key] = facts[key]
    error.update(at=now_iso(), instance_id=current_instance_id())
    return _enter_user_intervention(run.merge_id, run.context, RECONCILE_KIND_LOCAL_STATE_MISMATCH, error)


def _enter_retry_exhausted(run: _ReconcileRun, last_outcome: Optional[str]) -> dict:
    """(f): the round's cycle or integration budget is spent. Everything stays."""
    context = run.context
    context["reconcile_last_outcome"] = last_outcome
    error = {
        "code": "reconcile_retry_exhausted",
        "cycles": int(context.get("reconcile_cycle_count") or 0),
        "integrations": len(preserve.round_integrations(run.merge_id, context)),
        "last_outcome": last_outcome, "at": now_iso(), "instance_id": current_instance_id(),
        "prior_push_error": _prior_push_error(context),
    }
    return _enter_user_intervention(run.merge_id, context, RECONCILE_KIND_RETRY_EXHAUSTED, error)


def _enter_auth_required(run: _ReconcileRun, stage: str, cause: str,
                         returncode: Optional[int], detail: Optional[str]) -> dict:
    """(e): credentials or permissions were refused. No retry, reset or hand-off."""
    error = {
        "code": "reconcile_auth_rejected", "cause": cause, "stage": stage,
        "returncode": returncode, "detail": (detail or "git command failed")[:300],
        "at": now_iso(), "instance_id": current_instance_id(),
    }
    return _enter_user_intervention(run.merge_id, run.context, RECONCILE_KIND_AUTH_REQUIRED, error)


def _reconcile_transient(run: _ReconcileRun, inputs, reason: str) -> dict:
    """§3.6: keep ``push_remote_unknown`` and the back-off written at lock time, unless
    this was the last cycle allowed — then (f) at once, with no further schedule."""
    decision = reconcile_plan.transient(inputs, reason)
    if decision.action == reconcile_plan.EXHAUSTED:
        return _enter_retry_exhausted(run, reason)
    run.context["reconcile_last_outcome"] = reason
    db_git.set_session_context(run.merge_id, run.context)
    return {"ok": True, "result": {"status": "retry_scheduled"}}


def _reconcile_ancestry(root: Path, ancestor: Optional[str], descendant: Optional[str]) -> str:
    if not _is_sha40(ancestor) or not _is_sha40(descendant):
        return reconcile_plan.ERROR
    proc = _run_git(["merge-base", "--is-ancestor", ancestor, descendant],
                    cwd=root, timeout=GIT_LOCAL_TIMEOUT_SEC)
    if proc.returncode == 0:
        return reconcile_plan.YES
    if proc.returncode == 1:
        return reconcile_plan.NO
    return reconcile_plan.ERROR


def _reconcile_local_state(root: Path, publish_commit: Optional[str]) -> tuple[str, dict]:
    """§3.2-3: HEAD == publish commit, no MERGE_HEAD, no tracked change."""
    head_proc = _run_git(["rev-parse", "--verify", "--quiet", "HEAD"], cwd=root,
                         timeout=GIT_LOCAL_TIMEOUT_SEC)
    head = (head_proc.stdout or "").strip() if head_proc.returncode == 0 else None
    merge_head = _run_git(["rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=root,
                          timeout=GIT_LOCAL_TIMEOUT_SEC)
    merge_head_present = merge_head.returncode == 0 and bool((merge_head.stdout or "").strip())
    status = _run_git(["status", "--porcelain", "--untracked-files=no"], cwd=root,
                      timeout=GIT_LOCAL_TIMEOUT_SEC)
    clean = status.returncode == 0 and not (status.stdout or "").strip()
    facts = {"expected_head": publish_commit, "observed_head": head or None,
             "merge_head_present": merge_head_present, "clean": clean}
    if not _is_sha40(publish_commit) or not _is_sha40(head):
        return reconcile_plan.LOCAL_MISMATCH, facts
    if head == publish_commit and not merge_head_present and clean:
        return reconcile_plan.LOCAL_OK, facts
    if not merge_head_present and clean and \
            _reconcile_ancestry(root, head, publish_commit) == reconcile_plan.YES:
        return reconcile_plan.LOCAL_RESTORABLE, facts
    return reconcile_plan.LOCAL_MISMATCH, facts
