"""Run finalization, the question-responder helpers (`finalize_responder.py`).

The row/JSON readers and context builders the question-responder dispatch uses, the open
questions a run raised, and the responder failure and settlement of a finished responder run.
The dispatch and continuation entry points, with the context built from a paused row, stay in finalize.py.

Moved out of finalize.py as is; finalize.py re-exports every name defined here.
"""

from __future__ import annotations

import json
from typing import Optional

from flowgate.ai.invoke.engine.runtime import (
    excerpt,
    logger,
)
from flowgate.ai.invoke.engine.finalize_stop import (
    PROVIDER_FAILED_STOP_CODE,
    provider_failure_of,
)
from flowgate.ai.invoke.engine.finalize_workflow import (
    _asking_item_seq,
)


def _json_map(value) -> Optional[dict]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


def _json_list(value) -> Optional[list]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else None
        except ValueError:
            return None
    return None


def _question_responder_candidates(rows: list[dict], requester_run_id: Optional[str]) -> list[dict]:
    """The open items this chain may auto-answer: AI-asked by ``requester_run_id`` and
    never touched by a responder before (boundaries 1 and 5)."""
    if not requester_run_id:
        return []
    return [
        row for row in rows
        if (row.get("asker_kind") or "") == "ai"
        and row.get("asker_ai_run_id") == requester_run_id
        and not row.get("responder_state")
    ]


def _responder_context_from_run(run: dict) -> dict:
    """Dispatch context for the hop that just stopped on question_pending."""
    return {
        "doc_ref": run.get("doc_ref"),
        "requester_run_id": run.get("run_id"),
        "asker_provider_id": run.get("provider_id"),
        "reviewer_overrides": run.get("continuation_reviewer_overrides"),
        "review_count_overrides": run.get("continuation_review_count_overrides"),
        "base_provider_id": run.get("continuation_base_provider_id"),
        "instruction_mode": run.get("continuation_instruction_mode"),
        "auto_approve_item_seqs": run.get("continuation_auto_approve_item_seqs"),
        "project_id": run.get("project_id"),
        "issued_to": run.get("issued_to"),
        "api_base_url": run.get("api_base_url"),
    }


def _responder_context_from_paused_row(row: dict, responder_run: dict) -> dict:
    """Dispatch context for the NEXT item, rebuilt from the parked chain's durable row so a
    restart between two questions loses nothing the first dispatch had (F2)."""
    requester_run_id = row.get("stop_run_id")
    base_provider_id = row.get("continuation_base_provider_id")
    requester: dict = {}
    if requester_run_id:
        # The system row keeps the header pick only when it was pinned; the requester's
        # own durable run row still says which provider actually ran the hop.
        try:
            from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

            requester = db_runs.get(requester_run_id) or {}
        except Exception:
            logger.warning("question responder: requester run lookup failed for %s",
                           requester_run_id, exc_info=True)
    if not base_provider_id:
        base_provider_id = requester.get("provider_id")
    return {
        "doc_ref": row.get("doc_ref") or responder_run.get("doc_ref"),
        # the container the previous responder just answered in is searched
        # first. A hop parked at its hand-off already moved the spine's anchor onto the
        # document it submitted, while its remaining questions still sit beside Q1.
        "anchors": [responder_run.get("doc_ref")] if responder_run.get("doc_ref") else [],
        # ...and the step that ASKED keeps its own reviewer: once that hop filled its slot
        # the spine's current hop is the next step, whose reviewer never saw the question.
        "item_seq": _asking_item_seq(requester),
        "requester_run_id": requester_run_id,
        "asker_provider_id": requester.get("provider_id"),
        "reviewer_overrides": _json_map(row.get("continuation_reviewer_overrides")),
        "review_count_overrides": _json_map(row.get("continuation_review_count_overrides")),
        "base_provider_id": base_provider_id,
        "instruction_mode": row.get("continuation_instruction_mode"),
        "auto_approve_item_seqs": _json_list(row.get("continuation_auto_approve_item_seqs")),
        "project_id": responder_run.get("project_id"),
        "issued_to": responder_run.get("issued_to") or row.get("paused_by"),
        "api_base_url": responder_run.get("api_base_url"),
    }


def open_questions_raised_by_run(group_id: Optional[str], run_id: Optional[str]) -> list[dict]:
    """Every unanswered AI item ``run_id`` raised anywhere in ``group_id``, oldest first.

    Keyed on ``asker_ai_run_id`` exactly like boundary 1, but group-wide instead of the
    spine's current anchor: by the time a hop hands off, the anchor has moved onto the
    document it submitted, while its question still sits on the container it was
    registered against. Each row carries that container's document as ``anchor_doc_id``.
    Raises on a read failure -- the caller decides what an unreadable probe means.
    """
    if not group_id or not run_id:
        return []
    from flowgate.workspace.question.repository import questions as db_questions
    from flowgate.workspace.question.repository import question_items as db_question_items

    found: list[dict] = []
    for doc_id in db_questions.list_open_doc_ids_by_group(group_id) or []:
        container = db_questions.get_container_by_doc(doc_id)
        if container is None:
            continue
        for row in db_question_items.list_unanswered(container["id"]) or []:
            if (row.get("asker_kind") or "") == "ai" and row.get("asker_ai_run_id") == run_id:
                found.append({**row, "anchor_doc_id": doc_id})
    found.sort(key=lambda row: int(row.get("id") or 0))
    return found


def responder_failure_of(run: dict) -> tuple[str, str]:
    """(error_code, message) for a responder run that ended without an answer (F3).

    The codes keep technical outcomes apart the way the earlier implementation asks: a timeout, a cancel, a
    provider failure and a worker that simply registered nothing are different problems
    with different remedies, and none of them is 'the user must decide'.
    """
    end_reason = run.get("end_reason")
    stop_code = run.get("stop_code")
    if end_reason == "cancelled" or stop_code == "cancelled":
        code = "cancelled"
    elif end_reason == "timeout" or stop_code == "timeout":
        code = "timeout"
    elif (
        end_reason == "all_providers_failed"
        or stop_code in ("providers_exhausted", PROVIDER_FAILED_STOP_CODE)
        or provider_failure_of(run) is not None
    ):
        code = "provider_failed"
    elif run.get("lease_denied_code") or stop_code == "group_lease_denied":
        code = "group_lease_denied"
    else:
        code = "no_answer_registered"
    message = run.get("stop_reason")
    if not message:
        tail = excerpt(run.get("last_message"))
        message = (
            f"Responder run {run.get('run_id')} ended ({end_reason or 'unknown'}) without "
            f"registering an answer."
        )
        if tail:
            message += f" Last worker message: {tail}"
    return code, message


def _settle_question_responder_run(run: dict, items: list[dict]) -> Optional[str]:
    """Close the item(s) this responder run owned: 'answered' | 'user_decision' | 'failed'.

    Reads the item fresh: an answer that landed from anyone (this run, a human in the
    meantime) counts as answered; an escalate signal this run sent stays as it is; a
    'dispatched' claim still held by this run with no answer is a technical failure
    (`responder_failure_of`). The failure write is a CAS (answer_count = 0 and this run's
    'dispatched' claim): when it changes nothing, something committed after the read --
    typically a person's answer -- so the item is read again and settled by what it
    really is now instead of being reported 'failed' (the earlier implementation review: reporting
    'failed' there stopped the sequence while Q3 stayed open and nothing resumed).
    Returns the dominant outcome -- anything that is not an answer stops the sequence
    (boundary 5).
    """
    from flowgate.workspace.question.repository import question_items as db_question_items
    from flowgate.workspace.question import q as q_service

    run_id = run.get("run_id")
    outcome: Optional[str] = None
    for item in items:
        fresh = db_question_items.get_by_pk(item["id"]) or item
        state = fresh.get("responder_state")
        if (
            int(fresh.get("answer_count") or 0) == 0
            and state == db_question_items.RESPONDER_DISPATCHED
            and fresh.get("responder_run_id") == run_id
        ):
            code, message = responder_failure_of(run)
            if q_service.mark_responder_failed(
                item["id"], code, message, run_id=run_id,
                actor_user_id=run.get("issued_to"), notify_audience=run.get("issued_to"),
            ):
                outcome = db_question_items.RESPONDER_FAILED
                continue
            # The CAS lost: settle by the row as it is after the competing write.
            fresh = db_question_items.get_by_pk(item["id"]) or fresh
            state = fresh.get("responder_state")
        if int(fresh.get("answer_count") or 0) > 0:
            db_question_items.set_responder_state(
                item["id"], db_question_items.RESPONDER_ANSWERED, None, None, run_id=run_id,
            )
            outcome = outcome or db_question_items.RESPONDER_ANSWERED
            continue
        if state == db_question_items.RESPONDER_USER_DECISION:
            outcome = db_question_items.RESPONDER_USER_DECISION
            continue
        if state in (db_question_items.RESPONDER_FAILED, db_question_items.RESPONDER_DISPATCHED):
            # 'failed' (already recorded) or a 'dispatched' this run could not close (the
            # failure write was refused or errored with no answer behind it): not an
            # answer, so the sequence stops here.
            outcome = db_question_items.RESPONDER_FAILED
    return outcome
