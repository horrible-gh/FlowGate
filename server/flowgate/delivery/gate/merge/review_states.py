"""Names of the general-merge review state machine and of its push reconciliation.

Split out of ``review.py``, which imports these names back and re-exports them. This module imports
nothing from ``review``.
"""
from __future__ import annotations

from flowgate.delivery.gate.merge.finalize import reconcile_plan


# TR revert/reapply conflicts have stopped at a human commit press since 0332 (see
# TR_CONFLICT_REVIEW_* above); this extends the same stop-and-look principle to an
# ordinary finalize merge, whose resolution used to commit and push itself the
# moment conflict markers were gone. The full state machine lives in the session's
# free-form `context` (no schema change, matching every TR field before it):
#
#   review_state          resolved_pending_review | re_review | applying |
#                         reconciling | completed
#   auto_authority        recorded ONLY by record_auto_authority, from a human's
#                         [Invoke AI] or direct [Submit resolution] press — never from a
#                         resolve/approve/reject request's own fields
#   snapshot_tree/_manifest, base_head, merge_head, expected_remote_head,
#   review_fingerprint    the ONE frozen commit-candidate the human reviews,
#                         approves against, and that is committed verbatim
#   resolver_baseline     {base_head, merge_head} captured at session creation —
#                         a reject re-runs THIS SAME merge to regenerate byte-
#                         identical conflict markers, rather than hand-snapshotting
#                         every conflicted file's raw index stage
#   approval_attempt_id, merge_commit, apply_phase   idempotent approval/push
#   reconciliation_kind, reconcile_next_at, reconcile_attempt_count   push outcome
#                         unknown → durable retry, survives a server restart
#   conversation          human/AI turns exchanged before approval

REVIEW_STATE_PENDING = "resolved_pending_review"
REVIEW_STATE_RE_REVIEW = "re_review"
REVIEW_STATE_APPLYING = "applying"
REVIEW_STATE_RECONCILING = "reconciling"
REVIEW_STATE_COMPLETED = "completed"
REVIEW_PENDING_STATES = (REVIEW_STATE_PENDING, REVIEW_STATE_RE_REVIEW)

REVIEW_FINGERPRINT_VERSION = "flowgate-review-fingerprint-v1"
MAX_CHAT_TURNS = 20
MAX_CHAT_MESSAGE_CHARS = 4000
PUSH_RECONCILE_DELAYS_SEC = (0, 1, 3)
PUSH_RECONCILE_RETRY_INTERVAL_SEC = 60
# Reconciliation kinds a durable worker (§2.8.1) is allowed to keep retrying.
RECONCILE_AUTO_RETRY_KINDS = ("push_remote_unknown", "post_push_cleanup")
# the approved resolution commit could not be pinned/verified under
# refs/flowgate/preserve/. Deliberately NOT auto-retried: nothing is pushed, synced or
# reset until a person re-runs the idempotent preserve.ensure_preserved.
RECONCILE_KIND_PRESERVE_FAILED = "preserve_failed"
# the non-destructive reconcile state machine (git/reconcile_plan.py).
RECONCILE_MAX_CYCLES = reconcile_plan.RECONCILE_MAX_CYCLES            # 5 cycles per round
RECONCILE_MAX_INTEGRATIONS = reconcile_plan.RECONCILE_MAX_INTEGRATIONS  # 2 per round
RECONCILE_BACKOFF_MAX_SEC = reconcile_plan.RECONCILE_BACKOFF_MAX_SEC    # 900
RECONCILE_KIND_PUSH_REMOTE_THIRD = "push_remote_third"
RECONCILE_KIND_AUTH_REQUIRED = "reconcile_auth_required"
RECONCILE_KIND_RETRY_EXHAUSTED = "reconcile_retry_exhausted"
RECONCILE_KIND_RESET_FAILED = "reconcile_reset_failed"
RECONCILE_KIND_LOCAL_STATE_MISMATCH = "reconcile_local_state_mismatch"
# Every kind here waits for a person: review_state=reconciling, reconcile_next_at=None,
# and none of them is in RECONCILE_AUTO_RETRY_KINDS (asserted by the earlier implementation tests).
RECONCILE_USER_INTERVENTION_KINDS = (
    RECONCILE_KIND_PRESERVE_FAILED, RECONCILE_KIND_PUSH_REMOTE_THIRD,
    RECONCILE_KIND_AUTH_REQUIRED, RECONCILE_KIND_RETRY_EXHAUSTED,
    RECONCILE_KIND_RESET_FAILED, RECONCILE_KIND_LOCAL_STATE_MISMATCH,
)
INTEGRATION_COMMITS_MAX = 20
