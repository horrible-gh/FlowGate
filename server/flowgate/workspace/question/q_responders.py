"""Automatic responder outcomes of the Q&A service: technical failure, hand-off to a person, startup recovery.

``q`` re-exports every name defined here.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.workspace.question.repository import question_items as db_question_items
from flowgate.infra.events.event_types import EventType
from flowgate.infra.events.publisher import FlowEvent, publish_event_threadsafe
from flowgate.workspace.question.q_common import AI_SYSTEM_USER

logger = logging.getLogger(__name__)


def _notify_responder_state(
    audience: Optional[str],
    doc_id: str,
    project_id: Optional[str],
    item_id: int,
    *,
    state: str,
    error_code: Optional[str],
    message: Optional[str],
    run_id: Optional[str],
) -> None:
    """The automatic responder left this item unanswered — refresh + toast.

    Carries the state so the toast can tell a technical failure from an explicit
    hand-off, but the panel re-reads the item (`fg:qa_refresh`) for the durable truth.
    """
    if not audience:
        return
    publish_event_threadsafe(FlowEvent(
        event_type=EventType.QNA_RESPONDER_STATE_CHANGED,
        payload={
            "doc_id": doc_id,
            "project_id": project_id,
            "item_id": item_id,
            "state": state,
            "error_code": error_code,
            "message": message,
            "run_id": run_id,
        },
        audience=audience,
        project=project_id,
        doc_id=doc_id,
    ))



# ── Automatic responder outcomes ────────────────
#
# Three outcomes of a responder run are kept apart on purpose (the earlier implementation "failure ≠ normal answer ≠
# human judgment needed"): an answer row (register_answer above), a TECHNICAL failure
# (mark_responder_failed — the item stays open and can be re-dispatched from the panel),
# and the responder's EXPLICIT hand-off to a person (escalate_to_user — nothing retries
# it; a human answers). None of them touches the container status or the parked chain:
# `auto_resume_answered_chain`'s open-Q gate keeps the original run parked until the LAST
# of its own hop's items carries an answer (unrelated open items do not count).

RESPONDER_ERROR_USER_DECISION = "user_decision_required"
_RESPONDER_MESSAGE_MAX = 2000


def _clip_message(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    text = str(text).strip()
    return text[:_RESPONDER_MESSAGE_MAX] if text else None


def _announce_responder_state(
    container: dict,
    item: dict,
    *,
    state: str,
    error_code: Optional[str],
    message: Optional[str],
    run_id: Optional[str],
    actor_user_id: Optional[str],
    notify_audience: Optional[str],
) -> None:
    """SSE refresh/toast + the durable notification-feed row. Best-effort on both."""
    doc_id = container.get("doc_id")
    project_id = container.get("project_id")
    try:
        _notify_responder_state(
            notify_audience or container.get("pm_id") or container.get("created_by"),
            doc_id, project_id, item["id"],
            state=state, error_code=error_code, message=message, run_id=run_id,
        )
    except Exception:
        logger.warning("responder state notice failed for %s/%s", doc_id, item.get("id"),
                       exc_info=True)
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        doc = db_documents.get_by_id(doc_id) if doc_id else None
        event_logger.log_question_responder_event(
            event_type=(
                event_logger.EVT_QNA_USER_DECISION_REQUIRED
                if state == db_question_items.RESPONDER_USER_DECISION
                else event_logger.EVT_QNA_RESPONDER_FAILED
            ),
            project_id=project_id or (doc or {}).get("project_id") or "",
            actor_user_id=actor_user_id or container.get("created_by") or AI_SYSTEM_USER,
            group_id=(doc or {}).get("group_id"),
            document_id=(doc or {}).get("id"),
            doc_id=doc_id,
            item_id=item.get("id"),
            item_seq=item.get("seq"),
            run_id=run_id,
            error_code=error_code,
            message=message,
            requested_provider_id=item.get("responder_requested_provider_id"),
        )
    except Exception:
        logger.warning("responder state event failed for %s/%s", doc_id, item.get("id"),
                       exc_info=True)


def mark_responder_failed(
    item_id: int,
    error_code: str,
    message: Optional[str],
    *,
    run_id: Optional[str] = None,
    actor_user_id: Optional[str] = None,
    notify_audience: Optional[str] = None,
) -> bool:
    """Record a TECHNICAL responder failure on the item (state 'failed').

    Never flags an item that already carries an answer, and with ``run_id`` only the
    owning run's finalization can write it (its own 'dispatched' claim). Without
    ``run_id`` (an admission refusal: this attempt never claimed the item) it never
    touches a 'dispatched' claim or a 'user_decision' hand-off at all -- a claim is
    written inside the issue builder BEFORE the run is registered live, so a liveness
    probe cannot tell a dead claim from one that is just starting (review).
    The reads below only pick the early exits; the write itself is one CAS
    (``fail_responder``: answer_count = 0, plus the owner's 'dispatched' claim with
    ``run_id``, or the very state/run the caller read without it), so an answer or a new
    claim committed after these reads is never relabelled 'failed'. Returns whether the
    state changed (and was announced).
    """
    item = db_question_items.get_by_pk(item_id)
    if item is None or int(item.get("answer_count") or 0) > 0:
        return False
    observed_state = item.get("responder_state")
    if run_id is None and observed_state in (
        db_question_items.RESPONDER_DISPATCHED, db_question_items.RESPONDER_USER_DECISION,
    ):
        return False
    changed = db_question_items.fail_responder(
        item_id, error_code, _clip_message(message), run_id=run_id,
        observed_state=observed_state, observed_run_id=item.get("responder_run_id"),
    )
    if not changed:
        return False
    container = db_questions.get_by_pk(item["question_id"]) or {}
    _announce_responder_state(
        container, item,
        state=db_question_items.RESPONDER_FAILED, error_code=error_code,
        message=_clip_message(message), run_id=run_id or item.get("responder_run_id"),
        actor_user_id=actor_user_id, notify_audience=notify_audience,
    )
    return True


def escalate_to_user(
    doc_id: str,
    item_id: int,
    reason: str,
    *,
    writer_ai_run_id: Optional[str],
    actor_user_id: Optional[str] = None,
    notify_audience: Optional[str] = None,
    policy_item: Optional[str] = None,
) -> dict:
    """The assigned AI responder says a HUMAN must decide this question.

    ``policy_item`` — the question policy's item that makes it a person's — is kept
    on the item as the first line of its hand-off message (``question_turn.escalation_message``), so the Q tells why
    (read back as ``handoff_policy_item``).

    A separate signal from an answer POST: no answer row is written, answer_count stays 0,
    the container stays 'pending' and the parked chain stays parked. Only the responder
    run that was dispatched for this very item (``question_items.responder_run_id``) may
    send it — a work AI's own token, a copied mention or a session cannot — and an item
    that already has an answer cannot be escalated. Idempotent for a repeated signal
    from the same run.
    """
    reason = (reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="reason must not be empty")
    container = db_questions.get_container_by_doc(doc_id)
    if container is None:
        raise HTTPException(status_code=404, detail=f"Question container for {doc_id} does not exist")
    item = db_question_items.get_by_pk(item_id)
    if item is None or item["question_id"] != container["id"]:
        raise HTTPException(
            status_code=404,
            detail=f"question_item {item_id} does not belong to document {doc_id}",
        )
    if not writer_ai_run_id or item.get("responder_run_id") != writer_ai_run_id:
        raise HTTPException(
            status_code=403,
            detail=(
                "Only the AI responder run dispatched for this question may hand it to a "
                "user."
            ),
        )
    if int(item.get("answer_count") or 0) > 0:
        raise HTTPException(status_code=409, detail="This question already has an answer.")
    from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415
    message = _clip_message(question_turn.escalation_message(reason, policy_item))
    if item.get("responder_state") == db_question_items.RESPONDER_USER_DECISION:
        return {
            "doc_id": doc_id, "item_id": item_id,
            "state": db_question_items.RESPONDER_USER_DECISION, "status": container["status"],
            "already": True,
        }
    # One CAS (review): only this run's 'dispatched' claim on a still
    # unanswered item becomes 'user_decision' — a person's answer that committed after the
    # checks above wins and the hand-off is refused instead of overwriting 'answered'.
    changed = db_question_items.escalate_responder(
        item_id, writer_ai_run_id, RESPONDER_ERROR_USER_DECISION, message,
    )
    if not changed:
        raise HTTPException(
            status_code=409,
            detail=(
                "This question was answered or its responder state changed concurrently; it "
                "was not handed to a user."
            ),
        )
    _announce_responder_state(
        container, item,
        state=db_question_items.RESPONDER_USER_DECISION,
        error_code=RESPONDER_ERROR_USER_DECISION, message=message, run_id=writer_ai_run_id,
        actor_user_id=actor_user_id, notify_audience=notify_audience,
    )
    return {
        "doc_id": doc_id, "item_id": item_id,
        "state": db_question_items.RESPONDER_USER_DECISION, "status": container["status"],
        "already": False,
    }


def is_question_responder_run(run_id: Optional[str]) -> bool:
    """Was ``run_id`` dispatched as an answer-only responder for some question item?

    Durable (question_items.responder_run_id), so it holds across a restart and for a
    manual [Request AI answer] run alike. False on lookup failure — the caller uses it to
    deny a responder a second kind of write, and an unknown run keeps the ordinary rules.
    """
    if not run_id:
        return False
    try:
        return bool(db_question_items.list_by_responder_run(run_id))
    except Exception:
        logger.warning("responder run lookup failed for %s", run_id, exc_info=True)
        return False


def startup_recover_question_responders() -> int:
    """Settle responder items whose run died with the previous process.

    At startup nothing is live, so every item still 'dispatched' belongs to a run that
    never finalized. An item that received an answer meanwhile is closed as 'answered';
    the rest become a visible 'failed / interrupted' the panel can re-dispatch — instead
    of a 'dispatched' that would block the next dispatch forever. Returns the number of
    rows settled.
    """
    try:
        rows = db_question_items.list_dispatched()
    except Exception:
        logger.warning("question responder startup sweep could not read items", exc_info=True)
        return 0
    settled = 0
    for row in rows:
        run_id = row.get("responder_run_id")
        try:
            from flowgate.ai.invoke.repository import ai_run_identity
            from flowgate.ai.invoke.engine import runtime as ai_runtime

            if ai_run_identity.foreign_run_id(run_id):
                continue  # dispatched by FlowGate v0.1 on the shared DB, not ours
            if run_id and ai_runtime.is_run_live(run_id):
                continue
            if int(row.get("answer_count") or 0) > 0:
                db_question_items.set_responder_state(
                    row["id"], db_question_items.RESPONDER_ANSWERED, None, None, run_id=run_id,
                )
                settled += 1
                continue
            if mark_responder_failed(
                row["id"], "interrupted",
                f"Responder run {run_id or '(unknown)'} was lost to a server restart before it "
                "registered an answer. Use [AI 답변 요청] on the question to dispatch it again.",
                run_id=run_id,
            ):
                settled += 1
        except Exception:
            logger.warning("question responder startup sweep failed for item %s",
                           row.get("id"), exc_info=True)
    if settled:
        logger.warning("[q_service] startup settled %d interrupted question responder(s)", settled)
    return settled
