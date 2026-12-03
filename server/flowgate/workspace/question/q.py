"""Q&A service — document-bound query/answer container.

Queries and answers are treated as sub-data hung off a document (`documents.doc_id`)
.
- One container per document (`questions.doc_id` UNIQUE), `q_id := doc_id`.
- A query (`question_items`) has a title, body, and asker (`asker_kind` human|ai).
- An answer (`answers`) is bidirectional human/AI (`author_kind`/`author_id`; AI has author_id NULL).

sqloader rule: no inline SQL. Go through queries.json + the db module.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any, Optional, Union

from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.workspace.question.repository import question_items as db_question_items
from flowgate.workspace.question.repository import answers as db_answers
from flowgate.account.identity.repository import users as db_users
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import get_store
from flowgate.infra.events.event_types import EventType
from flowgate.infra.events.publisher import FlowEvent, publish_event_threadsafe

# Reserved system user (DB0006 §4.1 seed). Used as the container created_by for paths
# with no human subject (AI registration / artifact-accompanied) to satisfy the
# created_by FK and NOT NULL constraints.
AI_SYSTEM_USER = "u-system"

logger = logging.getLogger(__name__)

QuestionInput = Union[str, dict]

# ── Option limits ─────────────────────────────────────────────────────
# question_items.options / answers.selected_options carry no DB-level CHECK — JSON
# validation has no common syntax across the three dialects (DB0007 §2) — so the
# validation below is the ONLY enforcement of every invariant in DB0007 §5.
MAX_OPTIONS = 10          # hard cap on options per question item (abuse guard)
MAX_OPTION_LABEL = 200    # max label length (after strip); long proposals go in the question body
# what an option may require before the asking card goes on when an answer selects it
# (``flowgate.flow.card.settings.wait.action_guard``): ``new_attempt`` — the card's work cannot go on in the attempt that asked.
OPTION_REQUIREMENTS = ("new_attempt",)
MAX_SELECTED = 1          # v1 is single-select


# ── SSE notifications ────────────────────────────────────────────────────────────

def _notify_q_registered(
    audience: Optional[str], doc_id: str, project_id: Optional[str], titles: list[str]
) -> None:
    """Notice event announcing a query registration to the console/UI.

    Conveys only the fact that something was 'registered', with no choice menu,
    recommendation, or default selection. A delivery failure does not affect
    registration success.
    """
    if not audience:
        return
    event = FlowEvent(
        event_type=EventType.QNA_Q_REGISTERED,
        payload={"doc_id": doc_id, "project_id": project_id, "titles": titles},
        audience=audience,
        project=project_id,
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
        doc_id=doc_id,
    ))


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


# ── Input normalization ──────────────────────────────────────────────────────────

def _option_entries(raw_options: Any) -> list[tuple[str, Optional[str]]]:
    """Validate a query item's raw options payload → [(stripped label, requires or None)].

    The request carries plain label strings; ids are always server-assigned
    (_assign_option_ids), so the request surface never accepts one.
    an option may also be ``{"label": ..., "requires": "new_attempt"}`` — the asking card does
    not go on after an answer selects it until that action happened (``OPTION_REQUIREMENTS``). No other key is taken.
    """
    if not isinstance(raw_options, list):
        raise HTTPException(status_code=400, detail="options must be an array of strings")
    if len(raw_options) > MAX_OPTIONS:
        raise HTTPException(
            status_code=400, detail=f"options must contain at most {MAX_OPTIONS} items"
        )
    labels: list[str] = []
    entries: list[tuple[str, Optional[str]]] = []
    for item in raw_options:
        requires: Optional[str] = None
        if isinstance(item, dict):
            if set(item) - {"label", "requires"} or not isinstance(item.get("label"), str):
                raise HTTPException(
                    status_code=400,
                    detail='each option must be a string label or {"label", "requires"}',
                )
            requires = item.get("requires")
            if requires is not None and requires not in OPTION_REQUIREMENTS:
                raise HTTPException(
                    status_code=400,
                    detail=f"option requires must be one of: {', '.join(OPTION_REQUIREMENTS)}",
                )
            item = item["label"]
        elif not isinstance(item, str):
            raise HTTPException(status_code=400, detail="each option must be a string label")
        label = item.strip()
        if not label:
            raise HTTPException(status_code=400, detail="option label must not be empty")
        if len(label) > MAX_OPTION_LABEL:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"option label must be {MAX_OPTION_LABEL} characters or fewer; "
                    "describe a long alternative in the question body instead"
                ),
            )
        if label in labels:
            raise HTTPException(status_code=400, detail=f"duplicate option label: {label}")
        labels.append(label)
        entries.append((label, requires))
    return entries


def _validate_options(raw_options: Any) -> list[str]:
    """The stripped labels of a valid options payload (``_option_entries``)."""
    return [label for label, _requires in _option_entries(raw_options)]


def _assign_option_ids(labels: list[str], requires: Optional[list[Optional[str]]] = None) -> list[dict]:
    """Labels → [{"id": "o1", "label": ...}, ...].

    An id only has to be unique within its item (an answer references it in item scope),
    and the 1-based position makes that structural. Options are immutable once registered
    — v1 has no edit/delete API — so ids are never reassigned and selected_options keeps
    referential integrity over time (DB0007 §5).
    """
    out: list[dict] = []
    for n, label in enumerate(labels, start=1):
        option = {"id": f"o{n}", "label": label}
        need = requires[n - 1] if requires and n - 1 < len(requires) else None
        if need:
            option["requires"] = need              # v02gui.0015 T3: only when set — other options stay byte-identical
        out.append(option)
    return out


def _dump_json(value: Any) -> str:
    """Serialize to compact JSON, keeping non-ASCII as-is so a stored label matches its
    original text byte for byte."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _normalize_questions(
    questions: list[QuestionInput],
) -> list[tuple[Optional[str], str, list[dict]]]:
    """[{title?, body, options?}|str, ...] → [(title, body, options), ...]. body is required.

    Options are normalized HERE rather than at the call site: the tuple this returns is the
    only thing add_questions writes, so an option normalized anywhere else would be dropped
    silently instead of raising. A plain-string question (legacy worker payload)
    normalizes to options=[] — byte-identical behaviour to before this extension.
    """
    out: list[tuple[Optional[str], str, list[dict]]] = []
    for q in questions:
        if isinstance(q, str):
            title, body, raw_options = None, q, []
        elif isinstance(q, dict):
            title = (q.get("title") or None)
            body = q.get("body") or ""
            raw_options = q.get("options") or []
        else:
            raise HTTPException(
                status_code=400, detail="question must be a string or {title, body, options}"
            )
        if not body or not body.strip():
            raise HTTPException(status_code=400, detail="question body must not be empty")
        entries = _option_entries(raw_options)
        out.append((title, body, _assign_option_ids([label for label, _ in entries],
                                                    [need for _, need in entries])))
    return out


def _parse_options(item: dict) -> list[dict]:
    """Stored options JSON → [{"id", "label"}]. Unparseable →.

    Unreachable on the live path (the single write gate validates before storing), but a
    malformed row must not take down a read.
    """
    raw = item.get("options")
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


# ── Lazy container creation (keyed by doc_id, the earlier implementation) ────────────────────────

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


# ── Question anchor correction (the earlier change) ──────────────────────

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
    if asker_kind == "ai" and pending:
        _notify_q_registered(
            audience=notify_audience or container.get("pm_id"), doc_id=doc_id,
            project_id=container.get("project_id"),
            titles=[normalized[r["index"]][0] or normalized[r["index"]][1][:40] for r in pending],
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
    body-only reader (ment assembly, the answer list) works unchanged (DB0007 §5).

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
    # Review rej_01M4HRWSVP3M0BSH findings 3/4: the run dispatched as this item's responder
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
        # Picked-only: the label verbatim becomes the body (BODY_FILL, the earlier implementation).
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
            # [AI 답변 요청] run or a person), the item is no longer waiting on a responder.
            db_question_items.set_responder_state(
                item_id, db_question_items.RESPONDER_ANSWERED, None, None,
            )
        unanswered = db_question_items.list_unanswered(container["id"])
        if not unanswered and q_status != "done":
            db_questions.update_status(doc_id, "done")
            q_status = "done"

    all_answers = db_answers.list_by_question_item(item_id)
    answer_id: Optional[int] = all_answers[-1]["id"] if all_answers else None

    _notify_q_answered(
        audience=notify_audience,
        doc_id=doc_id,
        project_id=container.get("project_id"),
        item_id=item_id,
        unanswered_count=len(unanswered),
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
        "group_id": (db_documents.get_by_id(doc_id) or {}).get("group_id"), "doc_id": doc_id, "item_id": item_id,
        "asker_kind": item.get("asker_kind"), "asker_ai_run_id": item.get("asker_ai_run_id"),
        "author_kind": author_kind,
    }
    if not after_release(lambda: ai_run_end_hooks.question_answered(answered)):
        ai_run_end_hooks.question_answered(answered)
    return result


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

    F57 ⓪ rule 3 (0057 0001-R 4.3.1): ``policy_item`` — the question policy's item that makes it a person's — is kept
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
    manual [AI 답변 요청] run alike. False on lookup failure — the caller uses it to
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


# ── Lookup ───────────────────────────────────────────────────────────────────────

def _parse_selected_options(answer: dict) -> list[str]:
    """Stored selected_options JSON → list of option ids. Unparseable →."""
    raw = answer.get("selected_options")
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [o for o in parsed if isinstance(o, str)] if isinstance(parsed, list) else []


def _provider_view(run_id: Any, provider_id: Any, provider_name: Any) -> Optional[dict]:
    """Nest one AI run/provider snapshot into the canonical public shape.

    None when there is no evidence at all — a human item, or an AI item whose token
    carried no bound run (legacy row / [Copy Mention] hand-off) — so the UI can render
    an explicit "external/unconfirmed" label instead of a fabricated provider name.
    """
    if not run_id and not provider_id and not provider_name:
        return None
    return {"ai_run_id": run_id, "ai_provider_id": provider_id, "ai_provider_name": provider_name}


def _responder_view(item_dict: dict) -> Optional[dict]:
    """Pop the migration-142 responder columns into one nested block.

    None when no in-app responder ever touched the item (legacy rows, human-only Q&A), so
    the UI shows nothing rather than an empty state machine.
    """
    state = item_dict.pop("responder_state", None)
    run_id = item_dict.pop("responder_run_id", None)
    requested = item_dict.pop("responder_requested_provider_id", None)
    source = item_dict.pop("responder_provider_source", None)
    code = item_dict.pop("responder_error_code", None)
    message = item_dict.pop("responder_error_message", None)
    attempts = item_dict.pop("responder_attempts", None)
    updated_at = item_dict.pop("responder_updated_at", None)
    if not state:
        return None
    return {
        "state": state,
        "run_id": run_id,
        "requested_provider_id": requested,
        "provider_source": source,
        "error_code": code,
        "error_message": message,
        "attempts": int(attempts or 0),
        "updated_at": updated_at,
    }


def _answer_provenance_view(answer_dict: dict) -> Optional[dict]:
    """Pop the requested-provider half of an AI answer's evidence.

    `author_provider` (above) keeps its 0582 shape — the ACTUAL provider. This sibling
    says what was ASKED for and whether a fallback ran, so a row can prove on its own
    that the assigned reviewer (or not) answered. None when there is no evidence.
    """
    requested = answer_dict.pop("author_requested_provider_id", None)
    source = answer_dict.pop("author_provider_source", None)
    fallback = answer_dict.pop("author_fallback_used", None)
    if requested is None and source is None and fallback is None:
        return None
    return {
        "requested_provider_id": requested,
        "provider_source": source,
        "fallback_used": None if fallback is None else bool(fallback),
    }


def get_qa_detail(doc_id: str) -> dict:
    """The document's query container + items + answers tree. Empty structure if no container.

    Returns {doc_id, status, items: [{...item, options: [{id, label}], answers: [...]}]}.
    options / selected_options are handed to the UI parsed, never as the stored JSON text.
    Each AI item (asker_kind/author_kind='ai') nests its raw asker_*/author_* columns
    into ``asker_provider``/``answer.provider`` — the same
    {ai_run_id, ai_provider_id, ai_provider_name} shape every other AI-provenance
    surface uses, rather than exposing the raw column names to the API.
    Every answer also carries ``author_name`` (``_attach_author_names``, the earlier change T-B5).
    """
    container = db_questions.get_container_by_doc(doc_id)
    if container is None:
        from flowgate.workspace.question.repository import question_search_audits as audits
        return {"doc_id": doc_id, "status": None, "items": [], "search_prechecks": audits.for_doc(doc_id)}

    items = db_question_items.list_by_question(container["id"])
    result = dict(container)
    result["doc_id"] = doc_id
    from flowgate.workspace.question.repository import question_search_audits as audits
    search_records = audits.for_doc(doc_id)
    result["search_prechecks"] = search_records
    result["items"] = []
    all_answers: list[dict] = []
    for item in items:
        item_dict = dict(item)
        item_dict["options"] = _parse_options(item)
        item_dict["asker_provider"] = _provider_view(
            item_dict.pop("asker_ai_run_id", None),
            item_dict.pop("asker_actual_provider_id", None),
            item_dict.pop("asker_actual_provider_name", None),
        )
        item_dict["responder"] = _responder_view(item_dict)
        record = next((r for r in search_records if item["id"] in r.get("added_item_ids", [])), None)
        item_dict["search_summary"] = audits.summary(record)
        answers = []
        for answer in db_answers.list_by_question_item(item["id"]):
            answer_dict = dict(answer)
            answer_dict["selected_options"] = _parse_selected_options(answer)
            answer_dict["author_provider"] = _provider_view(
                answer_dict.pop("author_ai_run_id", None),
                answer_dict.pop("author_actual_provider_id", None),
                answer_dict.pop("author_actual_provider_name", None),
            )
            answer_dict["author_provenance"] = _answer_provenance_view(answer_dict)
            answers.append(answer_dict)
            all_answers.append(answer_dict)
        item_dict["answers"] = answers
        result["items"].append(item_dict)
    _attach_author_names(all_answers)
    return result


def _attach_author_names(answers: list[dict]) -> None:
    """Add ``author_name`` to every answer.

    A person's answer gets ``users.username`` of its ``author_id`` (there is no display-name
    column), looked up once for the whole list; an AI answer, a person not found (a removed
    user) or a failed lookup reads null — the client then shows the generic "person" label.
    """
    human_ids = [a.get("author_id") for a in answers if a.get("author_kind") == "human" and a.get("author_id")]
    names: dict[str, str] = {}
    if human_ids:
        try:
            names = db_users.usernames_by_ids(human_ids)
        except Exception:
            logger.warning("[q] answer author name lookup failed", exc_info=True)
            names = {}
    for answer_dict in answers:
        author_id = answer_dict.get("author_id")
        answer_dict["author_name"] = (
            names.get(author_id) if answer_dict.get("author_kind") == "human" and author_id else None
        )


def get_answers_for_document(doc_id: str) -> list[dict]:
    """Array of Q&A pairs for document doc_id (legacy document_routes compatibility).

    Returns [{"id": item_id, "doc_id": doc_id, "Q": item_body, "A": latest_answer_body_or_null}, ...].
    """
    # this was 2 + N queries (container, items, then
    # one answers SELECT per item) on the GET /document path, which every worker
    # hits. question_items.qa_bundle_by_doc is the same data as one LEFT JOIN
    # already ordered by (seq, answer created_at), so the whole thing is one
    # query regardless of item count. Rows for an unanswered item carry
    # answer_body = NULL, which is exactly the "A": None this returned before.
    result: list[dict] = []
    for row in db_question_items.qa_bundle_by_doc(doc_id):
        seq = row.get("seq")
        if result and result[-1]["_seq"] == seq:
            # Later row for the same item = later answer (ORDER BY a.created_at).
            result[-1]["A"] = row.get("answer_body")
        else:
            result.append({"_seq": seq, "id": row.get("id"), "Q": row.get("body"), "A": row.get("answer_body")})
    return [{"id": r["id"], "doc_id": doc_id, "Q": r["Q"], "A": r["A"]} for r in result]


def open_item_snapshot(project_id: Optional[str] = None) -> list[dict]:
    """Read the shared open-question row snapshot, including document title enrichment."""
    return db_questions.list_open_items(project_id)


def project_open_items(rows: list[dict]) -> list[dict]:
    """Project a snapshot to the stable public /q item shape."""
    keys = ("doc_id", "seq", "title", "type_code")
    from flowgate.workspace.question.repository import question_search_audits as audits
    records = {doc_id: audits.for_doc(doc_id) for doc_id in {r.get("doc_id") for r in rows} if doc_id}
    result = []
    for row in rows:
        item = {key: row.get(key) for key in keys}
        record = next((r for r in records.get(row.get("doc_id"), []) if row.get("item_id") in r.get("added_item_ids", [])), None)
        item["search_summary"] = audits.summary(record)
        result.append(item)
    return result


def list_open_items(project_id: Optional[str] = None) -> list[dict]:
    """Aggregate of 'open queries' (items being answered, the design). project_id=None → all."""
    return project_open_items(open_item_snapshot(project_id))


def qa_bundle_by_doc(doc_id: str) -> list[dict]:
    """Q&A bundle for ment assembly."""
    return db_question_items.qa_bundle_by_doc(doc_id)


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
