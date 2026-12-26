"""The card's question wait (``question_wait``): an ended AI run as its durable row tells it, the open questions of
an AI run and who answered them, the requirements an answer satisfied, the automatic responder, whether the Flow's AI
is busy (the group lease or a Graph execution), the Graph's retry of an instruction or result stage and the wake of an
idle run.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import sqlalchemy as sa

from flowgate.ai.invoke.repository import group_ai_leases as db_leases
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.store import run_store
from flowgate.flow.card.settings.runtime.run_reads import (
    _lease_held, active_attempt_id, active_run, node_runs, project_of,
)
from flowgate.flow.card.settings.runtime.run_steps import load_context
from flowgate.flow.card.settings.runtime.auto_approval import _run_event

__all__ = ["flow_ai_busy", "retry_result_stage", "retry_instruction_stage", "wake_graph_run",
           "open_questions_of_ai_run", "open_ai_questions", "askers_answered_by", "ask_responder", "answered_requirements",
           "latest_execution", "record_action_required"]

_log = logging.getLogger(__name__)
_x = tables.graph_attempt_runs.c
_r = tables.graph_runs.c
_ev = tables.graph_run_events.c
_item = tables.question_items.c
_answer = tables.answers.c

def open_questions_of_ai_run(flow_id: str, ai_run_id: Optional[str]) -> list[dict]:
    """The questions ``ai_run_id`` asked in the Flow still unanswered, oldest first (``anchor_doc_id``: the document
    they hang on). Raises on a failed read."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415

    return open_questions_raised_by_run(flow_id, ai_run_id)


def open_ai_questions(flow_id: str) -> list[dict]:
    """Every unanswered AI-asked question of the Flow, oldest first (``anchor_doc_id`` as above). Raises on a failed
    read."""
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415
    from flowgate.workspace.question.repository import questions as db_questions  # noqa: PLC0415

    found: list[dict] = []
    for doc_id in db_questions.list_open_doc_ids_by_group(flow_id) or []:
        container = db_questions.get_container_by_doc(doc_id)
        for row in (db_question_items.list_unanswered(container["id"]) if container else None) or []:
            if (row.get("asker_kind") or "") == "ai" and row.get("asker_ai_run_id"):
                found.append({**row, "anchor_doc_id": doc_id})
    found.sort(key=lambda row: int(row.get("id") or 0))
    return found


def askers_answered_by(responder_run_id: str) -> set[str]:
    """The AI runs that asked the questions ``responder_run_id`` was the responder of."""
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415

    return {item["asker_ai_run_id"] for item in db_question_items.list_by_responder_run(responder_run_id) or []
            if item.get("asker_ai_run_id")}


def askers_answered_as_author(run_id: str) -> set[str]:
    """the AI runs that asked the questions ``run_id`` answered itself (an answer row with
    ``author_ai_run_id`` = ``run_id``) — a chat AI's answers, followed at the chat run's end."""
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415

    return {item["asker_ai_run_id"] for item in db_question_items.list_by_answer_run(run_id) or []
            if item.get("asker_ai_run_id") and (item.get("asker_kind") or "") == "ai"}


# ── the common guard of an answered step (T3, ``action_guard``) ──

ACTION_REQUIRED_CAUSE = "action_required"


def _json_list(raw) -> list:
    """A stored JSON array (``question_items.options`` / ``answers.selected_options``), else []."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def answered_requirements(asker_ai_run_id: str) -> frozenset:
    """the ``requires`` of the options the latest answer of each AI question ``asker_ai_run_id`` asked
    selected (``q_service``: an option ``{"id", "label", "requires"}``), e.g. ``{"new_attempt"}``; empty when none.
    Raises on a failed read."""
    asked = sa.null() if asker_ai_run_id is None else _item.asker_ai_run_id == asker_ai_run_id    # never IS NULL
    rows = get_store()._fetch_all(
        sa.select(_item.id.label("item_id"), _item.options, _answer.selected_options)
        .select_from(tables.question_items).join(tables.answers, _answer.question_item_id == _item.id)
        .where(asked, _item.asker_kind == "ai").order_by(_item.id, _answer.id)) or []
    latest: dict = {}
    for row in rows:                                        # the latest answer of each item decides
        latest[row["item_id"]] = row
    found: set = set()
    for row in latest.values():
        selected = {s for s in _json_list(row.get("selected_options")) if isinstance(s, str)}
        for option in _json_list(row.get("options")):
            if isinstance(option, dict) and option.get("id") in selected and isinstance(option.get("requires"), str):
                found.add(option["requires"])
    return frozenset(found)


def latest_execution(run_id: str, node_key: str) -> Optional[dict]:
    """``{attempt_id, exec_id, kind, status, ai_run_id}`` of the latest execution of the node's active
    attempt, or None (no active attempt, no execution, no ledger). Raises on a failed read."""
    attempt_id = run_store.active_attempt_id(run_id, node_key)
    if not attempt_id or not get_store().table_exists("graph_attempt_runs"):
        return None
    row = get_store()._fetch_one(
        sa.select(_x.exec_id, _x.kind, _x.status, _x.ai_run_id).where(_x.attempt_id == attempt_id)
        .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
    return {**dict(row), "attempt_id": attempt_id} if row else None


def record_action_required(flow_id: str, node_key: str, attempt_id: Optional[str], asker_ai_run_id: Optional[str],
                           phase: str, reason: str, next_action: str) -> bool:
    """the ``action_required`` run event (status unchanged, as B-1's) of a step ``action_guard`` held —
    once per asker run and attempt of the Flow's active run. True when written now. Never raises."""
    try:
        run_row = run_store.active_run(flow_id)
        if run_row is None:
            return False
        for row in run_store._all(
                sa.select(_ev.payload_json)
                .where(_ev.run_id == run_row["run_id"], _ev.cause == ACTION_REQUIRED_CAUSE)):
            try:
                data = json.loads(row.get("payload_json") or "null")
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and data.get("asker_ai_run_id") == asker_ai_run_id \
                    and data.get("attempt_id") == attempt_id:
                return False
    except Exception:  # noqa: BLE001 — the hold itself stands; only its record is skipped
        _log.warning("card action required record read failed flow=%s node=%s", flow_id, node_key, exc_info=True)
        return False
    _run_event(flow_id, ACTION_REQUIRED_CAUSE, reason, {"node_key": node_key, "attempt_id": attempt_id,
                                                        "asker_ai_run_id": asker_ai_run_id, "phase": phase,
                                                        "next_action": next_action})
    return True


def graph_run_state(flow_id: str) -> Optional[tuple[str, Optional[str]]]:
    """(status, idle_reason) of the Flow's active Graph run; None without one. Read only."""
    run_row = run_store.active_run(flow_id)
    if run_row is None:
        return None
    return run_row["status"], run_row.get("idle_reason")


def ask_responder(anchor_doc_id: str, item_id: int, issued_to: str, provider_id: Optional[str],
                  provider_source: str, *, default_tail: bool = True,
                  responder_candidates: Optional[list] = None,
                  invocation_origin: Optional[dict] = None) -> Optional[dict]:
    """Automatically start one question's responder with bounded startup fallback.

    Uses the shared answer engine; the Q&A panel keeps its explicit-provider policy.
    A refusal is recorded on the item and raised.
    """
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415
    from flowgate.flow.graph.engine.nodes.ai_node_starter import api_base_url  # noqa: PLC0415
    from flowgate.ai.invoke import q_answer_invoke as q_answer_invoke_service  # noqa: PLC0415

    doc = db_documents.get_by_id(anchor_doc_id)
    if doc is None:
        return None
    item = q_answer_invoke_service.resolve_item(anchor_doc_id, item_id)
    return q_answer_invoke_service.dispatch_answer_run(
        doc={**doc, "doc_id": anchor_doc_id}, item=item, issued_to=issued_to, api_base_url=api_base_url(issued_to),
        provider_id=provider_id, provider_source=provider_source, actor_user_id=issued_to,
        responder_candidates=responder_candidates or [], default_tail=default_tail, invocation_origin=invocation_origin)


def independent_question_responder(project_id: Optional[str], asker_provider_id: Optional[str],
                                  candidates: list[tuple[Optional[str], str]]) -> tuple[Optional[str], str]:
    """Use the common enabled-provider and actual-asker independence policy."""
    from flowgate.ai.invoke.engine import review as v01_review  # noqa: PLC0415

    return v01_review.independent_question_responder(project_id, asker_provider_id, candidates)


def mark_question_responder_failed(item_id: int, issued_to: Optional[str], reason: str = "no_independent_responder") -> bool:
    """Leave an automatically unassignable question open for a human in the existing Q&A panel. F57 ⓪ rule 2/3
    (0057 0001-R 4.3.1): only a set-up / infrastructure cause comes here, and the Q says which (``HANDOFF_REASONS``)."""
    from flowgate.workspace.question import q as q_service  # noqa: PLC0415

    return q_service.mark_responder_failed(
        item_id, reason, HANDOFF_REASONS.get(reason, HANDOFF_REASONS["no_independent_responder"]),
        actor_user_id=issued_to,
    )


# why a question goes to a person with no AI answer attempted (the Q's ``responder_error_message``)
HANDOFF_REASONS = {
    "no_independent_responder": "질문한 AI와 다른 켜진 AI가 없어 자동 답변을 맡길 수 없습니다(설정·인프라 문제: AI를 하나 더 "
                                "켜거나 카드의 검수 AI를 지정하십시오). 사람의 답을 기다립니다. "
                                "No independent enabled responder could be established; awaiting a human answer.",
    "asker_unknown": "질문한 AI를 알 수 없어 그와 다른 답변 AI를 고를 수 없습니다(설정·인프라 문제). 사람의 답을 기다립니다.",
    "card_settings_unreadable": "카드의 역할 설정을 읽지 못해 답변 AI를 고를 수 없습니다(설정·인프라 문제). 사람의 답을 기다립니다.",
}


def flow_ai_busy(flow_id: str) -> bool:
    """An AI run holds the Flow's group lease, or a Graph execution of the Flow is requested / running: a new ordinary
    AI run (a question's responder) would be refused (``run_in_progress``) now."""
    if _lease_held(db_leases.get(flow_id)):
        return True
    if not get_store().table_exists("graph_attempt_runs"):
        return False
    return get_store()._fetch_one(
        sa.select(_x.run_id).select_from(tables.graph_attempt_runs).join(tables.graph_runs, _r.run_id == _x.run_id)
        .where(_r.group_id == flow_id, _x.status.in_(("requested", "running"))).limit(1)) is not None


def retry_result_stage(flow_id: str, run_id: str, node_key: str, issued_to: str,
                       attempt_id: Optional[str] = None, *, idle_ok: bool = False,
                       defer: Optional[list] = None) -> bool:
    """``idle_ok``: an idle run takes it too — only under ``person_hold``."""
    return node_dispatch.retry_result_stage(flow_id, run_id, node_key, issued_to, project_of(flow_id),
                                            attempt_id=attempt_id, idle_ok=idle_ok, defer=defer)


def retry_instruction_stage(flow_id: str, run_id: str, node_key: str, issued_to: str, asker_ai_run_id: Optional[str],
                            target_doc_id: Optional[str], attempt_id: Optional[str] = None,
                            defer: Optional[list] = None) -> bool:
    """T-A1: the instruction stage written again on the same attempt after its questions were answered — only under
    ``person_hold`` (its refusal is judged ``idle_ok``)."""
    return node_dispatch.retry_instruction_stage(flow_id, run_id, node_key, issued_to, asker_ai_run_id, target_doc_id,
                                                 project_of(flow_id), attempt_id=attempt_id, defer=defer)


def instruction_continuation_due(run_id: str, node_key: str, asker_ai_run_id: Optional[str], *,
                                 answered: bool = True) -> bool:
    """T-A1: the node's instruction stage may go on from ``asker_ai_run_id``'s answers — that run's execution is
    still its active attempt's latest, none requested / running since, and (``answered``) its questions are all answered
    (the Graph's ``instruction_continuation_due``). False with no Graph handler: nothing goes on unjudged."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    row = next((r for r in run_store.node_runs(run_id) if r["node_key"] == node_key), None)
    if row is None:
        return False
    return bool(graph_execution_hooks.call("instruction_continuation_due", row, asker_ai_run_id, answered=answered))


def result_continuation_due(run_id: str, node_key: str, asker_ai_run_id: Optional[str]) -> bool:
    """(review rejection P2): the result writer ``asker_ai_run_id``'s step (the card's review or
    approval, ``review_stage._after_work``) may still go on from its answers — the node's active attempt has no requested
    / running execution and its latest execution is still a write (``asker_ai_run_id``'s, or one whose run the ledger
    never told). Once the review was requested (a loop execution of the attempt, whatever it ended in: passed,
    ``retry_exhausted``, held, refused) or the result written again, the same answers told again — a person's and the
    responder's, or late after the review ended without passing — take nothing. Read from the execution ledger: nothing
    is stored for it, a restart loses nothing."""
    if not asker_ai_run_id:
        return False
    if not get_store().table_exists("graph_attempt_runs"):
        return True                             # no execution ledger: nothing was requested since (as before)
    attempt_id = run_store.active_attempt_id(run_id, node_key)
    if not attempt_id:
        return False
    if get_store()._fetch_one(
            sa.select(_x.attempt_id)
            .where(_x.attempt_id == attempt_id, _x.status.in_(("requested", "running"))).limit(1)):
        return False
    latest = get_store()._fetch_one(
        sa.select(_x.kind, _x.ai_run_id).where(_x.attempt_id == attempt_id)
        .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
    if latest is None:
        return True
    return latest["kind"] == "write" and latest.get("ai_run_id") in (None, "", asker_ai_run_id)


def wake_graph_run(flow_id: str) -> bool:
    """The Flow's run may take up a card's step again: it is running, or idle and woken to running here (cause
    ``work_resumed``, reason ``question_answered``). False for a paused, stopping or stopped run and while a Time
    Machine operation is unfinished: the card waits for the next command or a person."""
    from flowgate.flow.graph.time_machine.operation import busy  # noqa: PLC0415
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415

    def body() -> bool:
        run_row = run_store.active_run(flow_id)
        if run_row is None:
            return False
        if run_row["status"] == run_store.RUNNING:
            return True
        if run_row["status"] != run_store.IDLE or run_row.get("idle_reason") == "stopped" or busy(flow_id):
            return False
        ctx = run_apply.load_context(run_row, project_of(flow_id), None)
        if run_store.set_run_status(run_row["run_id"], run_store.IDLE, run_store.RUNNING) != 1:
            return False
        ctx.run["idle_reason"] = None
        run_apply.emit_run_status(ctx, run_store.IDLE, run_store.RUNNING, "work_resumed", "question_answered")
        return True

    return bool(with_flow_guard(flow_id, body))
