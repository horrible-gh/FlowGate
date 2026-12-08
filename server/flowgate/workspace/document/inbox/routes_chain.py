"""Continuation helpers of the inbound endpoint: the API base, the continuation target, the chain end messages
and settling a completed step.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
from typing import Optional

from fastapi import HTTPException, Request

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS
from flowgate.delivery.report.commit import commit as tr_commit_service


def _inbox_api_base(request: Request) -> str:
    """API base URL for self-chain mentions (mirrors token_routes._build_api_base)."""
    from config import settings
    base = str(request.base_url).rstrip("/")
    context = settings.CONTEXT.rstrip("/")
    return f"{base}{context}/api/v1"


def _normalize_continuation_target(
    target_seq: int,
    instruction_mode: Optional[str],
    completed_item: Optional[dict],
    wfseq,
) -> int:
    """Return the effective continuous boundary for the selected instruction mode.

    In ``auto_approved`` mode N/T are generated and approved by the server without an AI
    worker. A target on either instruction therefore means its paired AI report (NR/TR);
    otherwise the automatic instruction advance necessarily crosses the displayed boundary
    before the first worker can submit anything. ``ai_direct`` keeps N/T as independent AI
    targets. Any legacy/incomplete sequence data falls back to the original boundary.
    """
    if (instruction_mode or "auto_approved") != "auto_approved":
        return target_seq
    sequence_id = (completed_item or {}).get("sequence_id")
    if sequence_id is None:
        return target_seq

    try:
        items = wfseq.get_sequence_items(sequence_id)
    except Exception:
        return target_seq

    target_idx = next(
        (idx for idx, item in enumerate(items) if item.get("item_seq") == target_seq),
        None,
    )
    if target_idx is None:
        return target_seq

    instruction_type = str(items[target_idx].get("type") or "").upper()
    from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP
    report_type = AUTO_REPORT_MAP.get(instruction_type)
    if report_type is None or target_idx + 1 >= len(items):
        return target_seq

    paired = items[target_idx + 1]
    if str(paired.get("type") or "").upper() != report_type:
        return target_seq
    try:
        return int(paired["item_seq"])
    except (KeyError, TypeError, ValueError):
        return target_seq


# ── Continuous-chain stop signalling ────────────────────────
#
# Every stop below used to say WHY in one place only: the HTTP response body, whose only reader
# is a worker about to exit — which is how the review's chains died with the explanation still
# inside them. The code, the tag on the live run and the human's notification are now stamped
# by ai_invoke_service.stamp_chain_stop; what stays here is the sentence the worker reads.
#
# the fixed English sentences A~D. These OVERRIDE the mention:
# the mention still says "do not stop, continue with the enclosed token", and that instruction
# is only valid when a token was in fact enclosed. When the response says the chain ends here,
# the response wins — which is the contradiction these sentences exist to settle.
_CHAIN_END_TRIAGE_MESSAGE = (
    "{doc_id} registered, but the continuous chain STOPPED here. A human must triage. "
    "Do NOT continue and do NOT retry — end this session now."
)
_CHAIN_END_MESSAGES = {
    "hop_handoff": (
        "{doc_id} registered. Your chain step ends here: FlowGate starts the next step with a "
        "fresh worker. Do NOT wait for a next token and do NOT write the next document "
        "yourself — end this session now."
    ),
    "chain_completed": (
        "{doc_id} registered. The continuous run reached its target step and is COMPLETE. "
        "No further token will be issued — do NOT continue, do NOT write another document. "
        "End this session now."
    ),
    "head_slot_mismatch": _CHAIN_END_TRIAGE_MESSAGE,
    "approve_denied": _CHAIN_END_TRIAGE_MESSAGE,
    "approve_failed": _CHAIN_END_TRIAGE_MESSAGE,
    "advance_blocked": _CHAIN_END_TRIAGE_MESSAGE,
    "review_hold": (
        "{doc_id} registered. Review mode: the run waits for the human go before advancing. "
        "Do NOT continue — end this session now."
    ),
    # Not in §2.12's table, which lists only the branches that stop on their own account. A
    # user pause stops the worker just as hard, and leaving it on the default "You may end the
    # session." would leave the mention's "keep going" standing unopposed.
    "user_paused": (
        "{doc_id} registered. The continuous run is PAUSED by the user at this step boundary. "
        "No token is issued — do NOT continue and do NOT write another document. End this "
        "session now; a human resumes the chain from the miniplayer."
    ),
}


def _chain_message(chain: dict, doc_id: str) -> Optional[str]:
    """Which sentence the worker gets, in L0007 §2.12's exact order.

    A token in hand outranks everything — a semi-manned chain really does have to keep going.
    Otherwise, if the chain stopped, say so: the default "You may end the session." is far too
    mild to stand against a mention that spends four bullet points saying "do NOT stop".
    Returns None when neither applies, leaving that default in place.
    """
    if chain.get("next_token"):
        return (f"{doc_id} registered. Continuous run: proceed to the next "
                "step with next_token/next_mention.")
    sentence = _CHAIN_END_MESSAGES.get(chain.get("continuation_stop_code"))
    return sentence.format(doc_id=doc_id) if sentence else None


def settle_completed_step(
    *,
    project: str,
    group_id: Optional[str],
    doc_id: str,
    doc_type: str,
    actor_user_id: str,
    completed_seq: Optional[int],
    target_seq: Optional[int],
    user_paused_probe,
    to_end: bool = False,
    locale: Optional[str] = None,
) -> dict:
    """What happens after a step's output is accepted (0414 L0008 §2.7).

    Auto-approve -> target reached? -> user pause? -> continue. This used to live inline in
    _continuation_self_chain, which was fine while there was one caller. There are two now:
    a step with NO review gate settles here straight from the inbox (unchanged behaviour),
    and a step that just earned a `pass` verdict settles here from the engine. Two copies of
    this sequence would drift, and the drift would be silent.

    ``user_paused_probe`` is the one thing the two callers cannot share. The inbox asks
    ai_invoke_service.mark_user_paused, which needs the LIVE run still carrying the pause
    flag; by the time the engine gets here the hop that carried it has already finished, so
    it reads the durable paused row instead. The ORDER — pause checked after approval and
    before the next hop — is identical either way, which is the part that matters
    ("finish the in-progress step" includes its approval, P0008 S4/S5).

    Returns {"outcome": "completed" | "paused" | "continue" | "stopped", "stop_code", ...}.
    Never raises: the submitted document is already saved, and only the CONTINUATION stops.
    """
    from flowgate.workspace.document.core.routes import AUTO_COMPLETE_TYPES

    # what the approval produced beyond the transition itself. Rides every non-stop
    # return so the inbox can put it on the worker's envelope.
    settled_extra: dict = {}

    if (doc_type or "").upper() not in AUTO_COMPLETE_TYPES:
        # Permission source of truth = the SAME resolver the live approve button and
        # documents.create_next_approved use (workflow._get_user_permissions, the is_admin
        # stub). The real RBAC tables (user_project_roles / role_permissions) are
        # unpopulated on the live system, so permission_service.get_user_permissions
        # returns ∅ for an is_admin approver → this auto-approve ALWAYS paused with "lacks
        # document.approve" even though the human IS an approver. That is the reported
        # "continuous run stops at the work instruction" bug.
        # documents.py:create_next_approved warns both approval paths must move together;
        # this is the second path, previously left on the wrong (∅) resolver.
        from flowgate.account.identity.repository import users as _db_users
        from flowgate.flow.workflow.pipeline.routes import (
            _get_user_permissions as _resolve_user_permissions,
        )

        actor_user = _db_users.get_by_id(actor_user_id) or {
            "user_id": actor_user_id, "is_admin": 0,
        }
        approver_perms = _resolve_user_permissions(actor_user)
        if "document.approve" not in approver_perms:
            return {
                "outcome": "stopped",
                "stop_code": "approve_denied",
                "reason": (
                    "issuer lacks document.approve; awaiting human approval before continuing."
                ),
            }
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        from flowgate.workspace.document.core.mutation_policy import system_principal
        is_tr2 = (doc_type or "").upper() == "TR2"
        revision = int((db_docs.get_by_id(doc_id) or {}).get("revision_no") or 0)
        for retry_index in range(2 if is_tr2 else 1):
            request_key = None
            if is_tr2:
                identity = f"{doc_id}:{revision}:{retry_index}".encode("utf-8")
                request_key = "auto:" + hashlib.sha256(identity).hexdigest()[:48]
            try:
                transition_document_review(
                    doc_id=doc_id,
                    action="approve",
                    actor_user_id=actor_user_id,
                    user_permissions=approver_perms,
                    # Keep the worker's continuation locale on approval errors.
                    locale=template_provision.normalize_locale(locale),
                    mutation_principal=system_principal(user_id=actor_user_id,
                                                        group_id=group_id),
                    request_key=request_key,
                )
                break
            except Exception as exc:  # noqa: BLE001 — never 500 the saved submission
                if (is_tr2 and retry_index == 0
                        and isinstance(exc, tr2_service.Tr2ValidationError)
                        and exc.code != "tr2_in_progress"
                        and TR2_ERRORS.get(exc.code)
                        and TR2_ERRORS[exc.code].retryable):
                    continue
                return {
                    "outcome": "stopped",
                    "stop_code": "approve_failed",
                    "reason": f"auto-approve failed: {exc}",
                    "detail": str(exc),
                }
        # the second approval entry point. An unmanned
        # chain approves its TR here without ever touching the HTTP approve route, so
        # leaving this line out would mean TR commits exist only for hand-clicked
        # approvals — i.e. never, on the path this product actually runs. Same hook,
        # same payload; it returns None for every non-TR type and never raises.
        tr_commit_result = tr_commit_service.on_document_approved(doc_id)
        if tr_commit_result is not None:
            settled_extra["tr_commit"] = tr_commit_result
            # an unmanned chain has no response a person reads — the screen
            # only learns through SSE. There was no approval event at this spot before,
            # so the new event is emitted **only for a TR approval** rather than for every
            # type: the SSE flow of a non-TR document is unchanged to the letter. A
            # failure is ignored — the document is already approved.
            try:
                from flowgate.infra.events.publisher import (
                    FlowEvent,
                    broadcast_event_threadsafe,
                )
                from flowgate.infra.events.event_types import EventType
                broadcast_event_threadsafe(FlowEvent(
                    event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
                    payload={
                        "doc_id": doc_id,
                        "prev_status": "pending_review",
                        "next_status": "approved",
                        "rejection_reason": None,
                        "metadata": {"tr_commit": tr_commit_result},
                    },
                    audience="*",
                    doc_id=doc_id,
                    project=project,
                ))
            except Exception:
                import LogAssist.log as logger
                logger.warning("[inbox] tr_commit SSE emission failed (ignored)")

    if (doc_type or "").upper() == "TR2":
        # A strong approval is only a continuation point when its durable source
        # history agrees with the approved document. A canceled or conflicted row
        # must not launch the next unattended worker.
        from flowgate.delivery.report.tr2.history import source_history_state
        try:
            history_state = source_history_state(doc_id)
        except Exception:
            history_state = "invariant_error"
        if history_state != "aligned":
            return {
                **settled_extra,
                "outcome": "stopped",
                "stop_code": "approve_failed",
                "reason": f"TR2 source history is {history_state}",
                "detail": history_state,
            }

    # task 2: a run-to-end target is re-checked against the CURRENT sequence
    # right here, at the hop's own issuance/settlement point — not the number resolved
    # (possibly hops ago) when this call's target_seq argument was put together. Both
    # callers (the inbox's direct settle and review._settle_gate_pass's gated settle)
    # pass their own to_end, so a WP/human/worker expansion mid-run is picked up whichever
    # path this particular hop happens to settle through.
    if to_end:
        from flowgate.ai.invoke import service as _ai_invoke

        try:
            target_seq = _ai_invoke.resolve_continuation_target(doc_id, target_seq, to_end=True)
        except HTTPException as exc:
            return {
                **settled_extra,
                "outcome": "stopped",
                "stop_code": "advance_blocked",
                "reason": f"continuation target rebase failed: {exc.detail}",
                "detail": str(exc.detail),
            }

    # Target reached → stop the chain. Reached only AFTER the just-submitted document was
    # auto-approved above, so the last step ends approved (point 2), not left submitted.
    # and since a `pass` verdict is what brings the engine here, the LAST
    # step of a reviewed chain is reviewed too — the order is review, approve, finish.
    if completed_seq is not None and target_seq is not None and completed_seq >= target_seq:
        # a pause that never got its boundary (the target landed first)
        # must not survive chain termination — a leftover row would revive a ghost
        # "paused" card on the next miniplayer bootstrap. Best-effort, like the signal.
        try:
            from flowgate.ai.invoke.repository import ai_invoke_paused_chains as _db_paused
            if group_id:
                _db_paused.delete_by_group(group_id)
        except Exception:
            import LogAssist.log as logger
            logger.warning("[inbox] paused-row cleanup on chain end failed (ignored)")
        # R0001 group 0125 / NR0003 recommendation  1: record the explicit "연속작업 종료" signal that the
        # system previously lacked entirely. State-board aggregation only —
        # never a notification-feed event. Best-effort: a logging failure must not turn the
        # already-saved continuous run's clean stop into an error.
        try:
            from flowgate.flow.workflow.pipeline import event_logger as _event_logger
            ended_doc = db_docs.get_by_id(doc_id) or {}
            ended_pk = ended_doc.get("id")
            if ended_pk is not None:
                _event_logger.log_continuous_work_ended(
                    project_id=project,
                    actor_user_id=actor_user_id,
                    document_id=ended_pk,
                    doc_id=doc_id,
                    group_id=ended_doc.get("group_id"),
                    target_seq=target_seq,
                )
        except Exception as _sig_exc:  # noqa: BLE001 — best-effort state signal
            import LogAssist.log as logger
            logger.warning(
                f"[inbox] continuous_work_ended signal failed (ignored): {_sig_exc}"
            )
        return {"outcome": "completed", "stop_code": "chain_completed", **settled_extra}

    # Boundary pause check: evaluated once, right before the next
    # token would be minted, and BEFORE the advance-blocked pause so a user pause is never
    # mis-reported as a generic block. The row is NOT deleted here; the resume path consumes
    # it. Fail-open on a lookup error: a pause probe must never stall a healthy
    # unmanned chain with a 500.
    try:
        _user_paused = bool(user_paused_probe())
    except Exception:
        import LogAssist.log as logger
        logger.warning("[inbox] boundary pause identity probe failed (ignored)")
        _user_paused = False
    if _user_paused:
        return {
            **settled_extra,
            "outcome": "paused",
            "stop_code": "user_paused",
            "reason": (
                "paused by user at the step boundary; resume from the miniplayer "
                "(or the answer/ment-copy path) to continue."
            ),
        }
    return {"outcome": "continue", **settled_extra}
