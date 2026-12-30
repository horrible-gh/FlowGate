"""Q&A service — document-bound query/answer container.

Queries and answers are treated as sub-data hung off a document (`documents.doc_id`)
.
- One container per document (`questions.doc_id` UNIQUE), `q_id := doc_id`.
- A query (`question_items`) has a title, body, and asker (`asker_kind` human|ai).
- An answer (`answers`) is bidirectional human/AI (`author_kind`/`author_id`; AI has author_id NULL).

sqloader rule: no inline SQL. Go through queries.json + the db module.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any, Optional

from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.workspace.question.repository import question_items as db_question_items
from flowgate.workspace.question.repository import answers as db_answers
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import get_store
from flowgate.infra.events.event_types import EventType
from flowgate.infra.events.publisher import FlowEvent, publish_event_threadsafe
from flowgate.workspace.question.q_common import (  # noqa: F401 - re-exported
    AI_SYSTEM_USER,
    MAX_OPTION_LABEL,
    MAX_OPTIONS,
    MAX_SELECTED,
    OPTION_REQUIREMENTS,
    QuestionInput,
    _assign_option_ids,
    _dump_json,
    _normalize_questions,
    _option_entries,
    _parse_options,
    _validate_options,
)
from flowgate.workspace.question.q_responders import (  # noqa: F401 - re-exported
    RESPONDER_ERROR_USER_DECISION,
    _RESPONDER_MESSAGE_MAX,
    _announce_responder_state,
    _clip_message,
    _notify_responder_state,
    escalate_to_user,
    is_question_responder_run,
    mark_responder_failed,
    startup_recover_question_responders,
)
from flowgate.workspace.question.q_lookup import (  # noqa: F401 - re-exported
    _answer_provenance_view,
    _attach_author_names,
    _parse_selected_options,
    _provider_view,
    _responder_view,
    get_answers_for_document,
    get_qa_detail,
    list_open_items,
    open_item_snapshot,
    project_open_items,
    qa_bundle_by_doc,
)

logger = logging.getLogger(__name__)


# ── SSE notifications ────────────────────────────────────────────────────────────

def _notify_q_registered(
    audience: Optional[str], doc_id: str, project_id: Optional[str], titles: list[str],
    group_id: Optional[str] = None,
) -> None:
    """Notice event announcing a query registration to the console/UI.

    Conveys only the fact that something was 'registered', with no choice menu,
    recommendation, or default selection. A delivery failure does not affect
    registration success. ``group_id`` names the document's Flow, so an open Canvas
    of that Flow reads its cards again.
    """
    if not audience:
        return
    event = FlowEvent(
        event_type=EventType.QNA_Q_REGISTERED,
        payload={"doc_id": doc_id, "project_id": project_id, "titles": titles},
        audience=audience,
        project=project_id,
        group_id=group_id,
        doc_id=doc_id,
    )
    # add_questions runs inside a sync FastAPI route (POST /q/{doc_id}/questions),
    # i.e. a worker thread with no running event loop. The old asyncio.get_event_loop()
    # path raised RuntimeError there and was swallowed, so this event was never emitted
    # and the worker's Q stayed invisible until F5. publish_event_threadsafe
    # schedules onto the captured main loop — the same mechanism the working
    # workflow-decision broadcast uses.
    publish_event_threadsafe(event)


def _notify_q_answered(
    audience: Optional[str],
    doc_id: str,
    project_id: Optional[str],
    item_id: int,
    unanswered_count: int,
    group_id: Optional[str] = None,
) -> None:
    """Tell every tab for the answering user that server-side Q state changed."""
    if not audience:
        return
    publish_event_threadsafe(FlowEvent(
        event_type=EventType.QNA_ANSWER_REGISTERED,
        payload={
            "doc_id": doc_id,
            "project_id": project_id,
            "item_id": item_id,
            "unanswered_count": unanswered_count,
        },
        audience=audience,
        project=project_id,
        group_id=group_id,
        doc_id=doc_id,
    ))


# ── Lazy container creation (keyed by doc_id) ────────────────────────

def ensure_container(
    doc_id: str,
    project_id: Optional[str] = None,
    created_by: Optional[str] = None,
) -> dict:
    """Return the document's query container (lazily creating it if absent). Idempotent and race-safe.

    When created_by is unspecified, fill it with the reserved system user ('u-system')
    (the AI path). The human path passes that user's user_id from the caller. A
    UNIQUE(doc_id) race raises IntegrityError → re-SELECT.
    """
    existing = db_questions.get_container_by_doc(doc_id)
    if existing is not None:
        return existing

    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document {doc_id} does not exist")

    proj = project_id if project_id is not None else doc.get("project_id")
    title = doc.get("title") or doc_id
    creator = created_by or AI_SYSTEM_USER

    store = get_store()
    try:
        with store.transaction():
            if db_questions.get_container_by_doc(doc_id) is None:
                db_questions.insert_container_for_doc(
                    doc_id=doc_id, project_id=proj, title=title, created_by=creator
                )
    except sqlite3.IntegrityError:
        # Concurrent first-query race — another transaction created it first. Absorb via re-SELECT.
        pass

    container = db_questions.get_container_by_doc(doc_id)
    if container is None:
        raise HTTPException(status_code=500, detail="Failed to create question container")
    return container


# ── Question anchor correction ──────────────────────

def _resolve_non_ch_predecessor(
    sequence_id: int,
    exclude_item_id: Optional[int],
) -> Optional[str]:
    """Return the newest produced document that can visibly host Q&A.

    Workflow predecessor helpers intentionally retain CH results for mention and UI context.
    Question anchoring has the narrower contract, so it filters only in this service.
    """
    items = db_wfseq.get_sequence_items(sequence_id)
    candidates = sorted(items, key=lambda item: item.get("sort_order") or 0, reverse=True)
    for item in candidates:
        if item.get("id") == exclude_item_id:
            continue
        result_doc_id = item.get("result_doc_id")
        if not result_doc_id:
            continue
        result_doc = db_documents.get_by_id(result_doc_id)
        if result_doc is not None and result_doc.get("type_code") != "CH":
            return result_doc_id
    return None


def resolve_question_anchor(doc_id: str) -> str:
    """Determine the visible work-context document for an AI worker's question.

    CH remains valid workflow and predecessor context, but it has no Q&A surface. A CH
    candidate is therefore skipped here in favour of the newest earlier non-CH result,
    with the original workflow spine as the final fallback.
    """
    seq = db_wfseq.get_sequence_by_doc_id(doc_id)
    if seq is None:
        return doc_id
    head = db_wfseq.get_effective_head(seq["id"])
    if head is None:
        return doc_id

    head_result = head.get("result_doc_id")
    if head_result:
        result_doc = db_documents.get_by_id(head_result)
        if result_doc is not None and result_doc.get("type_code") != "CH":
            return head_result

    predecessor = _resolve_non_ch_predecessor(seq["id"], head.get("id"))
    return predecessor or doc_id


# ── Add question (human [+query] / AI registration §4 / AI artifact-accompanied §5) ──

def add_questions(
    doc_id: str,
    questions: list[QuestionInput],
    asker_kind: str = "human",
    created_by: Optional[str] = None,
    project_id: Optional[str] = None,
    notify_audience: Optional[str] = None,
    asker_provenance: Optional[dict] = None,
    document_accompanied: bool = False,
    policy_answers: Optional[dict] = None,
) -> dict:
    """Add N queries to the document's container (creating the container if absent).

    ``policy_answers`` ({question index: answer}, ``policy_precheck.decide``, computed by the route before its
    write session): a question the asker's QA policy leaves to the AI is not registered when it would otherwise be;
    its record carries the AI's decision (status ``policy_answered``).

    asker_kind: 'human'([+query]) | 'ai' (§3.3/§3.4 AI registration). A done container
    reverts to pending.
    ``asker_provenance`` is the AI run/provider snapshot the caller
    already resolved via ai_invoke.provenance.resolve_run_provenance — ignored for a
    human query, and legitimately {} for an AI query whose token carried no bound run.
    Returns {"doc_id", "added_item_ids": [...]}.
    """
    if not questions:
        raise HTTPException(status_code=400, detail="questions must contain at least one item")
    if asker_kind not in ("human", "ai"):
        raise HTTPException(status_code=400, detail="asker_kind must be 'human' or 'ai'")
    normalized = _normalize_questions(questions)
    _provenance = asker_provenance if asker_kind == "ai" and asker_provenance else {}

    target_doc = db_documents.get_by_id(doc_id)
    if target_doc is not None and target_doc.get("type_code") == "CH":
        raise HTTPException(
            status_code=400,
            detail=(
                "This is a conversation (CH) document and has no Q container. "
                "Ask the question directly in the conversation instead."
            ),
        )

    from flowgate.workspace.question import precheck
    project = (target_doc or {}).get("project_id") or project_id
    if not project:
        raise HTTPException(404, "Document project not found")
    results = precheck.prepare(doc_id, project, questions, normalized, _provenance, created_by)
    if policy_answers and asker_kind == "ai":
        from flowgate.workspace.question import policy_precheck
        policy_precheck.apply(results, policy_answers)
    blocked = any(r["status"] == "existing_answer_requires_reason" for r in results)
    # Batch contract: reason rejection blocks every pending insert. Reuse evidence is
    # still returned for each item; no partial batch of new questions is committed.
    if blocked:
        for record in results:
            if record["status"] == "pending_registration":
                record["status"] = "batch_blocked"
            precheck.persist(record, doc_id, project, _provenance)
        result = precheck.response(doc_id, results)
        if document_accompanied:
            return result
        raise HTTPException(409, {"code": "existing_answer_requires_reason", **result})

    pending = [r for r in results if r["status"] == "pending_registration"]
    store = get_store()
    with store.transaction():
        if pending:
            container = ensure_container(doc_id, project_id=project_id, created_by=created_by)
            qpk = container["id"]
            max_seq = db_question_items.get_max_seq(qpk)
            for offset, record in enumerate(pending, start=1):
                title, body, options = normalized[record["index"]]
                db_question_items.insert(
                    question_pk=qpk, seq=max_seq + offset, body=body,
                    title=title, asker_kind=asker_kind, options=_dump_json(options),
                    asker_ai_run_id=_provenance.get("ai_run_id"),
                    asker_actual_provider_id=_provenance.get("actual_provider_id"),
                    asker_actual_provider_name=_provenance.get("actual_provider_name"),
                )
                item = next(it for it in db_question_items.list_by_question(qpk) if it["seq"] == max_seq + offset)
                record.update(status="registered", added_item_ids=[item["id"]], next_action="await_answer")
            if container.get("status") == "done":
                db_questions.update_status(doc_id, "pending")
        for record in results:
            precheck.persist(record, doc_id, project, _provenance)
    if pending:
        # A person's question is announced as well: every open tab reads its questions again on this event.
        _notify_q_registered(
            audience=notify_audience or container.get("pm_id"), doc_id=doc_id,
            project_id=container.get("project_id"),
            titles=[normalized[r["index"]][0] or normalized[r["index"]][1][:40] for r in pending],
            group_id=(target_doc or {}).get("group_id"),
        )
    return precheck.response(doc_id, results)


# ── Last-answer → paused-chain continuation ────────

def _park_waits_on_open_question(row: dict, open_doc_ids: list[str]) -> bool:
    """Does the parked chain still wait on one of the group's open questions?

    A question_pending park waits on the questions ITS hop raised: both parks key on
    ``asker_ai_run_id`` (the Q-only probe in worker._retry_eligible and the hand-off park,
    ), and ``stop_run_id`` is that hop. Any other open item in the group -- a
    person's own question, another run's, an older one, on this container or another --
    is not what the chain stopped for, yet the group-wide rule kept it parked until somebody
    answered that too. A row without a stop run, a container that cannot
    be read, or an open document whose container is missing keep the group-wide rule.
    """
    requester_run_id = row.get("stop_run_id")
    if not requester_run_id:
        return True
    try:
        for doc_id in open_doc_ids:
            container = db_questions.get_container_by_doc(doc_id)
            if container is None:
                return True
            for item in db_question_items.list_unanswered(container["id"]) or []:
                if (
                    (item.get("asker_kind") or "") == "ai"
                    and item.get("asker_ai_run_id") == requester_run_id
                ):
                    return True
    except Exception:
        logger.warning("question auto-resume: open-item lookup failed for %s",
                       row.get("group_id"), exc_info=True)
        return True
    return False


def auto_resume_answered_chain(
    *,
    doc_id: str,
    api_base_url: str,
    locale: str = "ko",
    responder_run: Optional[dict] = None,
) -> Optional[dict]:
    """Resume the durable question_pending chain once the questions it waits on are answered.

    This is orchestration only: ai_invoke_service.resume_chain remains the one
    resume engine and its group lock + paused-row compare-and-swap remain the one
    exactly-once boundary. The helper is deliberately best-effort because an answer
    that was committed must never be rolled back or reported as failed merely because
    the continuation lost a race to cancel, another answer, or another process.

    It is called both from the answer write path (human answers and restart recovery)
    and after run finalization (an AI responder still owns the group lease while it
    POSTs its answer, so that first call is expected to defer until finalization).
    """
    try:
        doc = db_documents.get_by_id(doc_id)
        group_id = (doc or {}).get("group_id")
        if not group_id:
            return None

        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
        from flowgate.ai.invoke import service as ai_invoke_service

        row = db_paused.get_by_group(group_id)
        if (
            row is None
            or (row.get("stop_kind") or "user") != "system"
            or row.get("stop_code") != "question_pending"
        ):
            return None
        # A container can be done while another document in the same group still has
        # an unanswered item, so the group's open containers are read -- but only the
        # parked hop's OWN open items hold the chain (_park_waits_on_open_question).
        open_doc_ids = db_questions.list_open_doc_ids_by_group(group_id)
        if open_doc_ids and _park_waits_on_open_question(row, open_doc_ids):
            return None

        requester_run_id = row.get("stop_run_id")
        requester_provider_id = None
        if requester_run_id:
            try:
                requester = db_runs.get(requester_run_id)
                requester_provider_id = (requester or {}).get("provider_id")
            except Exception:
                logger.warning(
                    "question auto-resume requester lookup failed for %s",
                    requester_run_id,
                    exc_info=True,
                )

        trace = {
            "requester_run_id": requester_run_id,
            "requester_provider_id": requester_provider_id,
            "responder_run_id": (responder_run or {}).get("run_id"),
            "responder_provider_id": (responder_run or {}).get("provider_id"),
            "paused_chain_id": row.get("chain_id"),
            "resumed_run_id": None,
            "resumed_chain_id": None,
        }
        try:
            resumed = ai_invoke_service.resume_chain(
                group_id=group_id,
                # The paused chain belongs to its original requester, not necessarily
                # to the human/responder that supplied the final answer.
                user_id=row.get("paused_by"),
                api_base_url=api_base_url,
                locale=locale or "ko",
            )
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            logger.info(
                "question auto-resume deferred group_id=%s code=%s "
                "requester_run_id=%s responder_run_id=%s chain_id=%s stop_code=%s "
                "answer_check_item_ids=%s",
                group_id,
                detail.get("code") or exc.status_code,
                trace["requester_run_id"],
                trace["responder_run_id"],
                trace["paused_chain_id"],
                detail.get("stop_code"),
                detail.get("answer_check_item_ids"),
            )
            return None

        trace["resumed_run_id"] = resumed.get("run_id")
        trace["resumed_chain_id"] = resumed.get("chain_id")
        if resumed.get("answer_check_item_ids"):
            # the resumed review round checks the document against these answers.
            trace["answer_check_item_ids"] = list(resumed["answer_check_item_ids"])
        resumed["question_resume_trace"] = trace
        # Keep the correlation on the live run too, so GET status exposes the same
        # evidence as the immediate answer response. The structured log remains the
        # durable audit trail after this process exits.
        resumed_record = ai_invoke_service.get_run_record(trace["resumed_run_id"])
        if resumed_record is not None:
            resumed_record["question_resume_trace"] = dict(trace)
        logger.info(
            "question auto-resumed group_id=%s requester_run_id=%s "
            "requester_provider_id=%s responder_run_id=%s responder_provider_id=%s "
            "paused_chain_id=%s resumed_run_id=%s resumed_chain_id=%s",
            group_id,
            trace["requester_run_id"],
            trace["requester_provider_id"],
            trace["responder_run_id"],
            trace["responder_provider_id"],
            trace["paused_chain_id"],
            trace["resumed_run_id"],
            trace["resumed_chain_id"],
        )
        return trace
    except Exception:
        logger.warning(
            "question auto-resume failed for %s (answer remains committed)",
            doc_id,
            exc_info=True,
        )
        return None


# ── Register answer (human/AI bidirectional, atomicity the earlier implementation) ──────────

def register_answer(
    doc_id: str,
    item_id: int,
    body: str,
    author_kind: str = "human",
    author_id: Optional[str] = None,
    selected_option_ids: Optional[list[str]] = None,
    notify_audience: Optional[str] = None,
    author_provenance: Optional[dict] = None,
    auto_resume_api_base_url: Optional[str] = None,
    auto_resume_locale: str = "ko",
    writer_ai_run_id: Optional[str] = None,
) -> dict:
    """Register an answer to a query item and transition the container status (atomic).

    Wraps the four writes (insert answer → increment answer_count → status transition)
    in a single transaction to block partial commits. When author_kind='ai', author_id
    is NULL. When every item has answer_count≥1, status=done.

    An answer may pick an option, write freely, or do both. Picking alone fills
    body with the chosen option's label, so answers.body stays non-blank and every existing
    body-only reader (ment assembly, the answer list) works unchanged.

    ``writer_ai_run_id`` is the server-verified run bound to the AI
    token that is answering — NOT a request field. The run that registered the question
    (``question_items.asker_ai_run_id``) may not close its own question with it: a worker
    answering itself would mark the Q done and auto-resume the chain it parked, which is
    exactly the contract the regression ruled out. A human session passes None. An AI token with
    no bound run (the [Copy Mention] hand-off) also passes None and is not checked — it
    has no run identity to compare, and that path is already shown as external/unconfirmed.
    """
    if author_kind not in ("human", "ai"):
        raise HTTPException(status_code=400, detail="author_kind must be 'human' or 'ai'")
    if author_kind == "human" and not author_id:
        raise HTTPException(status_code=400, detail="author_id is required for human answers")
    if author_kind == "ai":
        author_id = None

    container = db_questions.get_container_by_doc(doc_id)
    if container is None:
        raise HTTPException(status_code=404, detail=f"Question container for {doc_id} does not exist")

    item = db_question_items.get_by_pk(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"question_item {item_id} does not exist")
    if item["question_id"] != container["id"]:
        raise HTTPException(
            status_code=404,
            detail=f"question_item {item_id} does not belong to document {doc_id}",
        )
    if (
        author_kind == "ai"
        and writer_ai_run_id
        and item.get("asker_ai_run_id")
        and item.get("asker_ai_run_id") == writer_ai_run_id
    ):
        raise HTTPException(
            status_code=403,
            detail=(
                "An AI run may not answer the question it registered itself. Leave it "
                "for the assigned responder or a user; the chain resumes once the answer "
                "lands."
            ),
        )
    # The run dispatched as this item's responder
    # answers at most once, only while nobody else has, and never after it handed the item
    # to a user (escalate). The checks here give the precise refusal; the CAS increment in
    # the transaction below is what actually holds against a concurrent human answer.
    responder_writer = bool(
        author_kind == "ai"
        and writer_ai_run_id
        and item.get("responder_run_id") == writer_ai_run_id
    )
    if responder_writer:
        if item.get("responder_state") == db_question_items.RESPONDER_USER_DECISION:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This question was handed to a user (user decision required); the "
                    "responder that escalated it may not answer it."
                ),
            )
        if int(item.get("answer_count") or 0) > 0:
            raise HTTPException(status_code=409, detail="This question already has an answer.")
    elif item.get("responder_state") and int(item.get("answer_count") or 0) > 0:
        # review: an item the automatic responder took on takes one answer from
        # anyone — a person answering after the responder's answer landed is refused, not
        # stacked as a second answer. The guarded increment below holds the same rule
        # against a read that is already stale.
        raise HTTPException(status_code=409, detail="This question already has an answer.")

    selected = list(selected_option_ids or [])
    if len(selected) > MAX_SELECTED:
        raise HTTPException(status_code=400, detail="only one option may be selected")
    options = _parse_options(item)
    labels_by_id = {o.get("id"): o.get("label", "") for o in options if isinstance(o, dict)}
    for oid in selected:
        # Covers items with no options at all — every id is unknown there.
        if oid not in labels_by_id:
            raise HTTPException(status_code=400, detail=f"unknown option id: {oid}")

    if not body or not body.strip():
        if not selected:
            raise HTTPException(status_code=400, detail="body must not be empty")
        # Picked-only: the label verbatim becomes the body (BODY_FILL).
        body = labels_by_id[selected[0]]
    # A body that is already written stays as written: submitting a pick alongside prose
    # keeps the prose as the body and records the pick in selected_options only.

    _provenance = author_provenance if author_kind == "ai" and author_provenance else {}
    q_status = container["status"]
    store = get_store()
    with store.transaction():
        if responder_writer and not db_question_items.increment_answer_count_for_responder(
            item_id, writer_ai_run_id,
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "This question was answered, escalated or re-claimed concurrently; the "
                    "responder's answer was not registered."
                ),
            )
        if not responder_writer and not db_question_items.increment_answer_count(pk=item_id):
            raise HTTPException(
                status_code=409,
                detail=(
                    "This question was answered concurrently by its AI responder; the "
                    "answer was not registered."
                ),
            )
        db_answers.insert(
            question_item_id=item_id, body=body,
            author_kind=author_kind, author_id=author_id,
            selected_options=_dump_json(selected),
            author_ai_run_id=_provenance.get("ai_run_id"),
            author_actual_provider_id=_provenance.get("actual_provider_id"),
            author_actual_provider_name=_provenance.get("actual_provider_name"),
            author_requested_provider_id=_provenance.get("requested_provider_id"),
            author_provider_source=_provenance.get("provider_source"),
            author_fallback_used=_provenance.get("fallback_used"),
        )
        if item.get("responder_state"):
            # whoever answered (the dispatched AI responder, a manual
            # [Request AI answer] run or a person), the item is no longer waiting on a responder.
            db_question_items.set_responder_state(
                item_id, db_question_items.RESPONDER_ANSWERED, None, None,
            )
        unanswered = db_question_items.list_unanswered(container["id"])
        if not unanswered and q_status != "done":
            db_questions.update_status(doc_id, "done")
            q_status = "done"

    all_answers = db_answers.list_by_question_item(item_id)
    answer_id: Optional[int] = all_answers[-1]["id"] if all_answers else None

    group_id = (db_documents.get_by_id(doc_id) or {}).get("group_id")
    _notify_q_answered(
        audience=notify_audience,
        doc_id=doc_id,
        project_id=container.get("project_id"),
        item_id=item_id,
        unanswered_count=len(unanswered),
        group_id=group_id,
    )

    result = {
        "doc_id": doc_id,
        "item_id": item_id,
        "answer_id": answer_id,
        "author_kind": author_kind,
        "status": q_status,
    }
    # an AI-asked item can be the one a parked chain waits on even while other,
    # unrelated items keep its container open; auto_resume_answered_chain decides that.
    if auto_resume_api_base_url and (not unanswered or (item.get("asker_kind") or "") == "ai"):
        trace = auto_resume_answered_chain(
            doc_id=doc_id,
            api_base_url=auto_resume_api_base_url,
            locale=auto_resume_locale,
        )
        if trace is not None:
            result["question_resume_trace"] = trace
    # a Graph card whose AI asked this goes on after its last answer (no handler: nothing). The answer route writes
    # under the document's Flow guard, and the card's next step takes that Flow's guard itself, which refuses to run
    # inside an open transaction: the hook waits until the guard is committed and released (``after_release``), and
    # runs at once when no guard is held.
    from flowgate.ai.invoke import run_end_hooks as ai_run_end_hooks
    from flowgate.flow.graph.canvas.flow_guard import after_release
    answered = {
        "group_id": group_id, "doc_id": doc_id, "item_id": item_id,
        "asker_kind": item.get("asker_kind"), "asker_ai_run_id": item.get("asker_ai_run_id"),
        "author_kind": author_kind,
    }
    if not after_release(lambda: ai_run_end_hooks.question_answered(answered)):
        ai_run_end_hooks.question_answered(answered)
    return result


def qa_context_doc_ids(doc_id: str) -> list[str]:
    """Target, relation ancestors and preceding sequence results, within its group.

    The target's own slot is the sequence boundary, even when an ancestor is the
    sequence root. Never pull later results into an older document's context.
    Cycles and shared ancestors are visited once. This is read-only enrichment;
    document/token authorization remains with the existing callers.
    """
    target = db_documents.get_by_id(doc_id)
    if not target:
        return []
    scope = (target.get("project_id"), target.get("group_id"))
    pending = [doc_id]
    seq = db_wfseq.get_sequence_for_member_doc(doc_id)
    if seq:
        items = db_wfseq.get_sequence_items(seq["id"])
        current = next((it for it in items if it.get("result_doc_id") == doc_id), None)
        pending.append(seq.get("doc_id"))
        # A root or an unknown slot has no proven sequence predecessors.
        # In particular, today's effective head is not an older document's boundary.
        if doc_id != seq.get("doc_id") and current is not None:
            pending.extend(
                it.get("result_doc_id")
                for it in sorted(items, key=lambda it: it.get("sort_order") or 0)
                if (it.get("sort_order") or 0) < (current.get("sort_order") or 0)
            )
    seen: set[str] = set()
    result: list[str] = []
    for candidate in pending:
        if not isinstance(candidate, str) or not candidate or candidate in seen:
            continue
        seen.add(candidate)
        doc = target if candidate == doc_id else db_documents.get_by_id(candidate)
        if not doc or (doc.get("project_id"), doc.get("group_id")) != scope:
            continue
        result.append(candidate)
        pending.extend([doc.get("triggered_by"), doc.get("target_id")])
    return result


def qa_bundle_for_context(doc_id: str) -> list[dict]:
    """Q&A rows with original document and item ids, including unanswered items."""
    return [
        {**row, "doc_id": source_id}
        for source_id in qa_context_doc_ids(doc_id)
        for row in qa_bundle_by_doc(source_id)
    ]
