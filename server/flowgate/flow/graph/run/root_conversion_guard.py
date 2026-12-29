"""Whether work going on in a Flow keeps its start card from changing kind (R <-> B).

``blocking_code`` answers for a confirmed Flow: the first reason that holds, in this order, or None:

    flow_test_running    the server runs a test of the Flow
    flow_merging         a result or a gate is being merged, a merge conflict is open, a Time Machine is unfinished
    flow_ai_running      the run works or stops, an AI execution is asked for or runs, a card's AI, review loop,
                         hand-off or commands go on
    flow_question_open   the root has an unanswered question or a paused AI chain, or a review loop waits for answers

``open_question_code`` answers for a Flow no Graph owns: ``flow_question_open`` while its root has an unanswered
question, and nothing else. A succession would leave that question on the old root, where nobody can answer it.

It only reads, and takes no guard itself: an answer that decides a write is asked for inside the Flow guard. A failed
read raises, or counts as that work going on where the read tells it so (a test card's code run, a card's running
cause): it is not taken for "nothing goes on". Who asks does not matter. The Flow's group AI lease, with the exception an
editing chat has for its own, is the caller's check: a card's AI holds an execution, not that lease.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.ai.invoke.repository import ai_invoke_paused_chains
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.verify.repository import ts_runs
from flowgate.flow.graph.ports import card_settings_ports
from flowgate.flow.graph.run import run_state
from flowgate.flow.graph.run.execution import settle, store as execution_store
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.time_machine.repository import read_snapshot
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.question.repository import questions

TEST_RUNNING = "flow_test_running"
MERGING = "flow_merging"
AI_RUNNING = "flow_ai_running"
QUESTION_OPEN = "flow_question_open"

WORKING_STATUSES = ("running", "stopping")
QUESTION_WAIT = "question_wait:"                # ``node_running_cause``: a review loop parked for its questions

_c = tables.graph_node_command_runs.c


def blocking_code(flow_id: str, root_doc_id: str) -> Optional[str]:
    """The code of what keeps the Flow's root ``root_doc_id`` (its live R / B document) from being converted now."""
    run = run_store.current_run(flow_id)
    if _test_running(flow_id, run):
        return TEST_RUNNING
    snapshot = read_snapshot(flow_id)
    if _merging(flow_id, run, snapshot):
        return MERGING
    causes = _card_causes(flow_id, run)
    if _ai_running(flow_id, run, snapshot, causes):
        return AI_RUNNING
    if _question_open(flow_id, root_doc_id, causes):
        return QUESTION_OPEN
    return None


def open_question_code(flow_id: str, root_doc_id: str) -> Optional[str]:
    """``flow_question_open`` while the root of a Flow no Graph owns has an unanswered question, or None."""
    return QUESTION_OPEN if _root_question_open(flow_id, root_doc_id) else None


def _test_running(flow_id: str, run: Optional[dict]) -> bool:
    """A test run of any document of the Flow, or a test card's code run about to start or to hand its card on (one
    that cannot be read counts)."""
    return ts_runs.get_active_by_group(flow_id) is not None or (
        run is not None and card_settings_ports.code_run_working(run["run_id"], unreadable=True))


def _merging(flow_id: str, run: Optional[dict], snapshot) -> bool:
    return bool(snapshot.integrations or snapshot.gate_jobs or snapshot.incomplete_operations
                or git_integration.get_open_session_by_group(flow_id)
                or (run is not None and result_merge.in_progress(run["run_id"])))


def _card_causes(flow_id: str, run: Optional[dict]) -> list[str]:
    """Why each card that is locked as running is so (``card_settings_ports.node_running_cause``)."""
    keys = {row["node_key"] for row in run_store.node_runs(run["run_id"])} if run is not None else set()
    latest = definition_store.latest_revision_no(flow_id)
    if latest is not None:
        revision = definition_store.run_revision(flow_id, latest) or {}
        keys |= {node["node_key"] for node in revision.get("nodes") or []}
    causes = (card_settings_ports.node_running_cause(flow_id, key) for key in sorted(keys))
    return [cause for cause in causes if cause]


def _ai_running(flow_id: str, run: Optional[dict], snapshot, causes: list[str]) -> bool:
    if any(not cause.startswith(QUESTION_WAIT) for cause in causes):
        return True
    if snapshot.executions or _commands_running(flow_id):
        return True
    if run is None:
        return False
    return (run["status"] in WORKING_STATUSES or execution_store.handing_off(run["run_id"])
            or settle.working(run_state.load_context(run, None, None), run_store.node_runs(run["run_id"])))


def _commands_running(flow_id: str) -> bool:
    """A command card's commands run, whoever started them (``settle.working`` tells the Graph run's own only)."""
    store = get_store()
    return store.table_exists("graph_node_command_runs") and store._fetch_one(
        sa.select(_c.command_run_id).where(_c.group_id == flow_id, _c.status == "running").limit(1)) is not None


def _root_question_open(flow_id: str, root_doc_id: str) -> bool:
    return root_doc_id in questions.list_open_doc_ids_by_group(flow_id)


def _question_open(flow_id: str, root_doc_id: str, causes: list[str]) -> bool:
    if causes or _root_question_open(flow_id, root_doc_id):
        return True                             # the causes left here are loops parked for their questions
    chain = ai_invoke_paused_chains.get_by_group(flow_id)
    return chain is not None and chain.get("doc_ref") == root_doc_id
