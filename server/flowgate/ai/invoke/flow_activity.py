"""The AI activity inside a project's Flows that every viewer of the Flow sees.

The bell's run tab lists the requesting user's own AI runs (``/ai-invoke/active-all``, the miniplayer's restore source,
unchanged). An automatic Q&A responder (AI answer request, ``q_answer_invoke.dispatch_answer_run``) answers a card's
question as part of the Flow's run, whoever started it, so its run is listed here for anyone who may read the project
(the Flow read permission, ``graph.http.envelope.authorize``), with the card whose question it answers:

    {"runs": [{"run_id", "group_id", "doc_ref", "status", "mode", "provider_name", "started_at",
               "kind": "qa_answer", "node_key", "card_name", "item_seq", "project_id", "project_name", "flow_title"}],
     "flows": [{"group_id", "ai_runs", "project_id", "project_name", "flow_title"}]}

The ``flows`` field names every Flow of the project where an AI run of any kind is live (a card's AI, a responder,
a chat command) with how many, so the bell shows its progress mark to whoever may read the project even when that Flow
is not open in their Designer.

A run is a responder while it holds a question item's live claim (``question_items.list_by_responder_run``, state
``dispatched``, unanswered). Its card is the Flow's open Graph node whose own AI asked it (``asker_ai_run_id`` among the
node's AI runs, as ``run_service.qa_responding_nodes`` reads it); ``card_name`` is that card's title
(``document_cards.card_titles``), null when no card is found (a legacy Flow) — the run is still listed. Only the given
project's runs are read; another project's never. With no project given, the runs of every project the reader may read
are listed. Reads only; a failed read of one run leaves that run out.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.account.identity.rbac import access
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects

logger = logging.getLogger(__name__)

QA_ANSWER_KIND = "qa_answer"


def flow_ai_activity(project_id: Optional[str], reader: dict) -> dict:
    """The live Q&A responder runs with their cards (see the module head), and ``flows``: every Flow with a live AI
    run of any kind, the bell's progress mark for a viewer who has not opened that Flow.

    ``project_id``: that project only; the caller has checked that ``reader`` (``{"user_id", "is_admin"}``) may read
    it. None: every project ``reader`` may read."""
    from flowgate.ai.invoke import service as ai_invoke_service  # noqa: PLC0415

    live_runs = ai_invoke_service.list_live_runs(project_id=project_id) or []

    def readable(column: str) -> tuple[str, list]:
        if project_id is not None:
            return "", []
        return access.member_permission_clause(reader, access.READ_PERMISSION, column)

    labels = db_groups.flow_labels([live.get("group_id") for live in live_runs], readable("g.project_id"))
    without_flow = [live.get("project_id") for live in live_runs if live.get("group_id") not in labels]
    names = db_projects.names_by_id(without_flow, readable("p.project_id")) if without_flow else {}
    runs = []
    working: dict[str, int] = {}
    for live in live_runs:
        label = labels.get(live.get("group_id"))
        if label is None:
            live_project = live.get("project_id") or project_id
            if project_id is None and live_project not in names:
                continue                              # a project the reader may not read
            label = _without_flow(live_project, names.get(live_project), live.get("group_id"))
            labels[live.get("group_id")] = label
        if live.get("project_id") not in (None, project_id or label["project_id"]):
            continue                                  # never another project's run
        if live.get("group_id"):
            working[live["group_id"]] = working.get(live["group_id"], 0) + 1
        try:
            row = _qa_answer_row(live)
        except Exception:  # noqa: BLE001 — one unreadable run must not blank the list
            logger.warning("flow ai activity read failed run=%s", live.get("run_id"), exc_info=True)
            continue
        if row is not None:
            runs.append({**row, **label})
    flows = [{"group_id": group_id, "ai_runs": count, **labels[group_id]}
             for group_id, count in sorted(working.items())]
    return {"ok": True, "runs": runs, "flows": flows}


def _without_flow(project_id: Optional[str], project_name: Optional[str], group_id: Optional[str]) -> dict:
    """The label of a run with no Flow row: a project-scoped run (``<project>.none.0000``) or a Flow that is gone."""
    return {"project_id": project_id, "project_name": project_name, "flow_title": group_id or None}


def _qa_answer_row(live: dict) -> Optional[dict]:
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415

    run_id = live.get("run_id")
    if not run_id:
        return None
    items = [item for item in db_question_items.list_by_responder_run(run_id) or []
             if item.get("responder_state") == db_question_items.RESPONDER_DISPATCHED
             and not int(item.get("answer_count") or 0)]
    if not items:
        return None                                   # not a responder (or its question is settled)
    item = min(items, key=lambda row: int(row.get("seq") or 0))
    flow_id = live.get("group_id") or ""
    node_key = _asking_node(flow_id, item.get("asker_ai_run_id"))
    card_name = _card_title(flow_id, node_key) if node_key else None
    return {
        "run_id": run_id,
        "group_id": flow_id,
        "doc_ref": live.get("doc_ref"),
        "status": live.get("status"),
        "mode": live.get("mode"),
        "provider_name": live.get("provider_name"),
        "started_at": live.get("started_at"),
        "kind": QA_ANSWER_KIND,
        "node_key": node_key,
        "card_name": card_name,
        "item_seq": item.get("seq"),
    }


def _asking_node(flow_id: str, asker_ai_run_id: Optional[str]) -> Optional[str]:
    """The open node of the Flow's Graph run whose own AI raised the question, else None."""
    if not flow_id or not asker_ai_run_id:
        return None
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    graph_run = run_store.active_run(flow_id)
    if graph_run is None:
        return None
    for row in run_store.node_runs(graph_run["run_id"]) or []:
        if row.get("status") != "open":
            continue
        if asker_ai_run_id in run_store.ai_runs_of_node(graph_run["run_id"], row["node_key"]):
            return row["node_key"]
    return None


def _card_title(flow_id: str, node_key: str) -> Optional[str]:
    from flowgate.flow.card.identity import document_cards  # noqa: PLC0415

    return (document_cards.card_titles(flow_id, [node_key]) or {}).get(node_key) or None
