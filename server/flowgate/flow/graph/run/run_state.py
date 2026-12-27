"""Reuse boundary of the Graph run state.

Everything this package takes from the v0.1 code goes through here, called only — never changed: the run store
(the run row, its node runs, its policy snapshot, the conditional status / command / idle reason updates), the run step
writes of ``run_apply`` (a decision, the run status event, the run state the resolver reads), the resolver's run
candidates (``frontier.command_candidates``, a step's targets applied), the completion policy restore and the node
approval state (``node_approval``: a gate, a card awaiting a person's approval, AI still working on a card in review).
(Hold): the Flow's run (``active_run``), the run context and the node state event (``load_context``,
``emit_node_state``) and the Graph error (``GraphApiError``); the whole run candidates (``frontier.run_candidates``, no
step applied: the idle reason ``hold``) and the Canvas refresh signal (``canvas_events.publish_canvas_changed``).
(the command result, ``command_result``): the run row and its event log as stored, the run / node
status event types, the Flow's card titles, an ended AI run's durable row and the run event each execution request
was made at (``execution_anchors``) — reads only.
(T-2): the node's intervention state (``node_approval.intervention``: ``needs_intervention`` /
``system_error`` of a general card in review that nothing completes) — no card awaits a person's approval any more.
(W6): a Q&A item's automatic responder state as stored (``question_responder_state``) — a read only.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.model import frontier
from flowgate.flow.graph.model.frontier import (
    MODE_FULL, MODE_STEP, Decision, command_candidates, run_candidates, virtual,
)
from flowgate.flow.graph.model.graph_model import SUBFLOW_START_NODE_TYPE
from flowgate.flow.graph.model.run_policies import (
    PolicySnapshotUnavailable, PolicyUndecided, policies_of,
)
from flowgate.flow.graph.engine.nodes import approval as node_approval
from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run.apply import (
    apply_decision, emit_node_state, emit_run_status, load_context, read_run_state,
)
from flowgate.flow.graph.engine.run import events as run_event_types
from flowgate.flow.graph.store import run_store, title_store

__all__ = ["MODE_FULL", "MODE_STEP", "RUNNING", "PAUSED", "IDLE", "GATE_NODE_TYPE", "AI_RUNNING", "NO_RESULT",
           "Decision", "PolicySnapshotUnavailable", "PolicyUndecided", "apply_decision", "command_candidates",
           "emit_run_status", "read_run_state", "node_runs", "completion_policy", "refusal", "awaiting_approval",
           "intervention", "NEEDS_INTERVENTION", "SYSTEM_ERROR",
           "set_run_status", "set_idle_reason", "set_run_command", "opened_through", "GraphApiError", "active_run", "load_context",
           "emit_node_state", "run_candidates", "publish_canvas_changed", "RUN_STATUS_EVENT", "NODE_STATE_EVENT",
           "run_by_id", "run_events", "node_titles", "ai_run_row", "execution_anchors", "question_responder_state"]

RUNNING, PAUSED, IDLE = run_store.RUNNING, run_store.PAUSED, run_store.IDLE
RUN_STATUS_EVENT, NODE_STATE_EVENT = run_event_types.RUN_STATUS, run_event_types.NODE_STATE
GATE_NODE_TYPE = node_approval.GATE_NODE_TYPE
AI_RUNNING, NO_RESULT = node_approval.AI_RUNNING, node_approval.NO_RESULT
NEEDS_INTERVENTION, SYSTEM_ERROR = node_approval.NEEDS_INTERVENTION, node_approval.SYSTEM_ERROR    # T-2

_e = tables.graph_attempt_runs.c


def active_run(flow_id: str):
    return run_store.active_run(flow_id)


def node_runs(run_id: str) -> list[dict]:
    return run_store.node_runs(run_id)


def completion_policy(run_id: str):
    """The run's completion policy from its snapshot (raises PolicyUndecided / PolicySnapshotUnavailable)."""
    return policies_of(run_store.policy_entries(run_id))["completion"]


def refusal(flow_id: str, row: dict, node_type):
    return node_approval.refusal(flow_id, row, node_type)


def awaiting_approval(flow_id: str, row: dict, node_type) -> bool:
    return node_approval.awaiting_approval(flow_id, row, node_type)


def intervention(flow_id: str, row: dict, node_type):
    """T-2: ``{"kind", "reason"}`` of a general card in review that nothing completes, else None."""
    return node_approval.intervention(flow_id, row, node_type)


def set_run_status(run_id: str, expected: str, status: str, idle_reason=None) -> int:
    return run_store.set_run_status(run_id, expected, status, idle_reason)


def set_idle_reason(run_id: str, idle_reason: str) -> int:
    return run_store.set_idle_reason(run_id, idle_reason)


def set_run_command(run_id: str, mode: str, step_node_keys, subflow_key=None) -> int:
    return run_store.set_run_command(run_id, mode, step_node_keys, subflow_key)


def opened_through(ctx, decision) -> list[str]:
    """The cards that open in the same step as ``decision``'s because it opens the start card of a subflow."""
    if not any((ctx.node_rows.get(key) or {}).get("node_type") == SUBFLOW_START_NODE_TYPE for key in decision.open):
        return []
    return frontier.opened_through(ctx.revision, virtual(read_run_state(ctx), Decision(
        node_transitions=decision.node_transitions, propagation_done=decision.propagation_done)),
        decision.open, policies_of(run_store.policy_entries(ctx.run_id)))


def run_by_id(run_id: str):
    return run_store.run_by_id(run_id)


def run_events(run_id: str) -> list[dict]:
    """The run's event log rows in ``event_seq`` order (run status and node state events)."""
    return run_store.events(run_id)


def node_titles(flow_id: str) -> dict:
    """``{node_key: {title, title_source, version}}`` of the Flow's cards (none before migration 155)."""
    return title_store.states(flow_id)


def ai_run_row(ai_run_id: str):
    """An ended AI run's durable row (``ai_invoke_runs``: its last message, stop and output tails), or None."""
    from flowgate.ai.invoke.repository import ai_invoke_runs  # noqa: PLC0415
    return ai_invoke_runs.get(ai_run_id) if ai_run_id else None


def execution_anchors(run_id: str) -> dict:
    """``{exec_id: run_event_seq}``: the run's ``last_event_seq`` the execution ledger stored with each request of the
    run (``execution_store.request``). A request stored before that has none (absent here)."""
    import json  # noqa: PLC0415
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415

    if not run_id or not get_store().table_exists("graph_attempt_runs"):
        return {}
    found = {}
    for row in run_store._all(sa.select(_e.exec_id, _e.request_json).where(_e.run_id == run_id)) or []:
        try:
            seq = json.loads(row["request_json"] or "{}").get("run_event_seq")
        except (TypeError, ValueError, AttributeError):
            continue
        if isinstance(seq, int) and not isinstance(seq, bool):
            found[row["exec_id"]] = seq
    return found


def question_responder_state(item_id):
    """(W6): the automatic responder state of the Q&A item ``item_id`` as stored
    (``question_items.responder_state``: ``dispatched`` / ``answered`` / ``failed`` / ``user_decision`` / None), or None when
    there is no such item. Raises on a failed read."""
    from flowgate.workspace.question.repository import question_items  # noqa: PLC0415
    row = question_items.get_by_pk(int(item_id))
    return (row or {}).get("responder_state")
