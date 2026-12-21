"""The final approval job's states and outcome, and the job view the approval response and the finalize state show.

Split out of ``approval.py``, which imports every name here back, so ``flowgate.delivery.gate.publish.approval``
still exports them. This module must not import ``approval``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Optional

from flowgate.delivery.gate.publish import approval_freeze
from flowgate.delivery.gate.jobs import runner as runner
from flowgate.delivery.gate.jobs import store as store
from flowgate.delivery.gate.merge.finalize import target as merge_target

# The logger of ``approval.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.publish.approval")

KIND = approval_freeze.KIND
REQUEST = approval_freeze.REQUEST
JOB = approval_freeze.JOB

# L 2.28 publish phases (after F5); "done" is the Runner's own APPLIED_TERMINAL row.
PUBLISH_PHASES = ("publish_pending", "admission", "fetched", "merge_inputs_recorded", "merged",
                  "push_started", "pushed", "db_finalize")

EXECUTED = "executed"
HANDED_OFF = "handed_off"
QUEUED = "queued"
RECOVERY = "recovery_required"
FAILED = "failed"

_TRANSIENT_CODES = frozenset(("git_busy", "push_rejected"))
_PERSISTENT_CODES = frozenset(("target_diverged", "base_diverged"))
# index_lock is distinct from ref_lock; both are transient.
_TRANSIENT_CAUSES = frozenset(("timeout", "network", "ref_lock", "index_lock"))
# 2 total observations = one recheck; unknown gets two rechecks. Both < default 8.
_PERSISTENT_MAX_ATTEMPTS = 2
_UNKNOWN_MAX_CONSECUTIVE = 3
_RETRY_EVIDENCE = "publish_retry"
_LEASE_CLEARED = {"lease_owner": None, "lease_token": None, "lease_until": None}
_HANDOFF_RESULT = "handed_off_to_conflict_review"

# what a terminal job's ``status`` alone cannot say. A conflict hand-off
# and an approval committed through the approval-retry route both end ``succeeded`` (the
# Runner's terminal contract), so the result's meaning rides beside it as ``outcome``.
OUTCOME_EXECUTED = "executed"
OUTCOME_HANDED_OFF = "handed_off"
OUTCOME_APPROVED_ELSEWHERE = "approved_elsewhere"

# the non-terminal transitions the screen is told about (SSE
# ``git_approval_job_changed``). Terminal ones keep their own events (git_finalize_done).
NOTIFY_STATUSES = frozenset(("freeze_wait", "blocked", "retry_wait", "recovery_required"))
APPROVAL_JOB_EVENT = "git_approval_job_changed"


@dataclass
class Outcome:
    """What one request (or claim) ended with; the router turns it into the response."""
    state: str
    job: Optional[dict] = None
    git: Optional[dict] = None
    approval: Optional[dict] = None
    document: Optional[dict] = None
    error: Optional[dict] = None
    http_status: int = 200
    extra: dict = field(default_factory=dict)


def _payload(job: dict) -> dict:
    return approval_freeze._payload(job)


def _evidence(job: dict) -> dict:
    return approval_freeze._json(job.get("evidence"))


def holder_of(job_id: str) -> str:
    return merge_target.JOB_HOLDER_PREFIX + job_id


# ── job view (P "Job query" shape, the fields the approval response carries) ──

def job_outcome(job: Optional[dict]) -> Optional[str]:
    """the meaning of a ``succeeded`` job — executed, handed off to the
    conflict review, or approved elsewhere (approval-retry route). failed/cancelled answer
    their status; a job that is not terminal has no outcome yet."""
    status = (job or {}).get("status")
    if status in ("failed", "cancelled"):
        return status
    if status != "succeeded":
        return None
    result = job.get("result")
    if result == _HANDOFF_RESULT:
        return OUTCOME_HANDED_OFF
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = None
    if isinstance(result, dict) and result.get("approved_elsewhere"):
        return OUTCOME_APPROVED_ELSEWHERE
    return OUTCOME_EXECUTED


def job_stage(job: Optional[dict]) -> Optional[str]:
    """The screen's reading of a job status: every waiting/executing
    status as it is, every terminal one as ``terminal`` (``outcome`` tells which)."""
    status = (job or {}).get("status")
    if not status:
        return None
    if status in runner.TERMINAL:
        return "terminal"
    return status


def job_view(job: Optional[dict]) -> Optional[dict]:
    if not job:
        return None
    view = {k: job.get(k) for k in (
        "job_id", "kind", "status", "phase", "project_id", "group_id", "frozen_sha",
        "blocked_domain", "blocked_operation", "wait_started_at", "last_error_code",
        "attempt_count", "created_at", "updated_at", "finished_at")}
    view["cancel_requested"] = int(job.get("cancel_requested") or 0) == 1
    view["retryable"] = job.get("retryable") in (1, True, None)
    view["cancelable"] = store.approval_cancelable(job)
    view["rejudgeable"] = store.approval_rejudgeable(job)
    view["outcome"] = job_outcome(job)
    view["stage"] = job_stage(job)
    view["doc_id"] = _payload(job).get("doc_id")
    view.update(_retry_view(job))
    return view


def _retry_view(job: dict) -> dict:
    """what the screen needs to explain a waiting retry / recovery — the last error's
    code and its stage/cause (never the diagnostic text or stderr), the attempt count with
    its ceiling, and when the next attempt is due. Empty for any other status."""
    if job.get("status") not in ("retry_wait", "recovery_required"):
        return {}
    attempt = _evidence(job).get("attempt_error")
    attempt = attempt if isinstance(attempt, dict) else {}
    # The evidence keeps the last *Git* attempt's error, but a DB-finalize failure or a
    # recovery verdict only replaces ``last_error_code``. Show stage/cause only when they
    # belong to the same error as the code on screen; never an older cause as the latest.
    if str(attempt.get("code") or "")[:64] != str(job.get("last_error_code") or ""):
        attempt = {}
    return {
        "error_stage": attempt.get("stage"),
        "error_cause": attempt.get("cause"),
        "max_attempts": store.retry_max_attempts(),
        "available_at": job.get("available_at"),
    }


def blocker_of(job: Optional[dict]) -> Optional[dict]:
    if not job or not job.get("blocked_domain"):
        return None
    return {"domain": job.get("blocked_domain"), "lock_key": job.get("blocked_lock_key"),
            "holder": job.get("blocked_holder"), "holder_kind": job.get("blocked_operation"),
            "since": job.get("wait_started_at")}


def approval_job_state(group_id: str) -> Optional[dict]:
    """the Group's live final approval job for the finalize state — the
    job view plus its blocker (the same ``blocker_of`` the approval response carries).
    None when no approval job of this Group is waiting or running."""
    job = active_job_of_group(group_id)
    if job is None:
        return None
    view = job_view(job)
    view["blocker"] = blocker_of(job)
    return view


def notify_progress(job: Optional[dict]) -> None:
    """tell the screen a final approval job moved into a waiting state
    (freeze_wait / blocked / retry_wait / recovery_required), from the request and from
    the Runner/Sweeper alike. Best effort: the screen re-reads the finalize state."""
    if not job or job.get("status") not in NOTIFY_STATUSES or not job.get("group_id"):
        return
    from flowgate.delivery.gate.merge import review as _gs
    try:
        view = job_view(job)
        view["blocker"] = blocker_of(job)
        _gs._emit(APPROVAL_JOB_EVENT, job["project_id"], job["group_id"], {
            "project": job["project_id"], "group_id": job["group_id"],
            "doc_id": view.get("doc_id"), "status": job.get("status"),
            "stage": view.get("stage"), "job": view,
        })
    except Exception:
        _log.warning("approval job progress event failed: %s", job.get("job_id"), exc_info=True)


def describe(job: Optional[dict]) -> Outcome:
    """Outcome of a job this request did not (or no longer) drive."""
    status = (job or {}).get("status")
    if status == "succeeded":
        handed = (job or {}).get("result") == _HANDOFF_RESULT
        return Outcome(HANDED_OFF if handed else EXECUTED, job=job)
    if status in ("failed", "cancelled"):
        code = (job or {}).get("last_error_code") or (job or {}).get("result") or status
        return Outcome(FAILED, job=job, http_status=409, error={
            "code": code, "message": f"final approval job {status}: {code}"})
    if status == "recovery_required":
        return Outcome(RECOVERY, job=job)
    return Outcome(QUEUED, job=job)


def active_job_of_group(group_id: str) -> Optional[dict]:
    """The Group's newest non-terminal approval job, if any (approval-retry route)."""
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    _request_cache.invalidate()
    jobs = db_jobs.active_jobs_of_group(group_id, KIND)
    return jobs[-1] if jobs else None
