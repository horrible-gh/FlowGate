"""Reads of the Flow's active run the card settings take: the node states and the running lock, the Flow's engine
ownership, which node an AI run or a result document belongs to (an AI run's node result is the one registered with
that run's own tokens, ``node_of_ai_run``), the open node a token was mapped to, whether the AI run of a node still
holds the Flow's group AI lease, the node's active attempt, the run's issuer and whether that run may take a person's
stage (``person_hold``), whether a verdict already answers a document's current submission, and a document's review
loops.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa

from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_review_loops
from flowgate.ai.invoke.repository import group_ai_leases as db_leases
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.model.graph_model import run_doc_type
from flowgate.flow.graph.projection import run_documents
from flowgate.flow.graph.projection.run_documents import registered_documents
from flowgate.flow.graph.ports import card_settings_ports
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.store import definition_store, run_store

__all__ = ["node_running", "node_running_cause", "test_run_active", "with_test_admission", "AdmissionBusy", "running_review_loop", "graph_owned", "project_of",
           "node_of_ai_run", "node_of_result", "open_node_of_token", "run_doc_type", "node_ai_run_active",
           "instruction_node_of_ai_run", "registered_instructions", "start_result_stage", "instruction_stage_failed",
           "attempt_of_ai_run", "attempt_owns", "attempt_hold", "active_run_id", "invalidated_documents", "ai_run_record",
           "no_result_node_of_ai_run", "node_of_key", "nodes_of_ai_run", "review_loop_row", "review_loop_active",
           "settle_graph_run", "person_plan_reviewed", "active_run", "node_run", "active_attempt_id", "run_issuer",
           "person_stage_open", "person_hold", "attempt_node", "submission_judged", "revision_reviewed", "submission_passed",
           "passed_round", "explicit_request", "node_runs", "result_ai_run", "stage_ai_run", "review_loops"]

_log = logging.getLogger(__name__)
_nd = tables.graph_node_documents.c
_x = tables.graph_attempt_runs.c
_r = tables.graph_runs.c
_a = tables.graph_node_attempts.c
_m = tables.graph_run_token_map.c
_t = tables.tokens.c

OPEN_NODE_STATUS = "open"
REVIEW_NODE_STATUS = "review"
STOPPED_LOOP_STAGE = "stopped"


def node_running(flow_id: str, node_key: str) -> bool:
    """The shared running lock: see node_running_cause for R4 and fail-closed rules.

    Causes are handoff, graph_exec:<id>, group_lease:<id>, review_loop:<id>.
    Only a latest/current-attempt loop or one with owner evidence protects the card.
    Unknown attempts and unreadable owner evidence keep the lock closed.
    """
    return node_running_cause(flow_id, node_key) is not None


def test_run_active(flow_id: str, node_key: str) -> bool:
    """A test run (``test_runs`` running / cancelling) of the card's scenario document; unreadable counts as one. Only
    a caller holding the test run admission lock (``delivery.verify.runs.service._admission_lock``) gets a lasting answer."""
    from flowgate.delivery.verify.repository import ts_runs  # noqa: PLC0415
    from flowgate.flow.card.documents import repository as card_documents  # noqa: PLC0415

    try:
        docs = {row["doc_id"] for row in card_documents.rows(flow_id, [node_key])
                if row.get("slot") == "scenario" and row.get("doc_id")}
        return any(ts_runs.get_running_by_doc(doc_id) for doc_id in docs)
    except Exception:  # noqa: BLE001 - fail closed, like the running lock
        _log.warning("test run state not read flow=%s node=%s", flow_id, node_key, exc_info=True)
        return True


class AdmissionBusy(Exception):
    """A test run kept the admission lock for the whole wait."""


def with_test_admission(flow_id: str, body):
    """``body`` in the Flow guard holding the test run admission lock, taken there without waiting (a human cascade
    waits for it inside its guard); a held lock leaves the guard and tries again until the Flow lock wait ends."""
    import time  # noqa: PLC0415

    from flowgate.delivery.verify.runs.service import _admission_lock  # noqa: PLC0415
    from flowgate.flow.graph.canvas.flow_guard import FLOW_LOCK_WAIT_SEC, with_flow_guard  # noqa: PLC0415

    deadline = time.monotonic() + FLOW_LOCK_WAIT_SEC
    while True:
        held = []

        def guarded():
            if not held:
                if not _admission_lock.acquire(blocking=False):
                    raise AdmissionBusy()
                held.append(True)
            return body()

        try:
            return with_flow_guard(flow_id, guarded)          # the lock is let go after the guard commits
        except AdmissionBusy:
            if time.monotonic() >= deadline:
                raise
        finally:
            if held:
                _admission_lock.release()
        time.sleep(0.2)


def node_running_cause(flow_id: str, node_key: str) -> Optional[str]:
    """Read-only running judgement, in priority order: handoff, graph_exec:<id>,
    group_lease:<id>, question_wait:<id> (a loop parked for its questions),
    review_loop:<id>, or None. Unknown ids use 'unknown'.

    R4 counts the document's latest loop on the current attempt (unknown attempts
    count too), and any loop with owner evidence. Unreadable evidence fails closed.
    Merely open, awaiting approval, done or error is not evidence of activity.
    """
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    if review_stage.ai_working(flow_id, node_key, None):
        if review_stage._handoff_pending(flow_id, node_key):
            return "handoff"
        return _node_ai_run_cause(flow_id, node_key)
    run_row = run_store.active_run(flow_id)
    row = next((r for r in run_store.node_runs(run_row["run_id"]) if r["node_key"] == node_key), None) if run_row else None
    docs = [row.get("result_doc_id"), row.get("instruction_doc_id")] if row else []
    if get_store().table_exists("graph_node_documents"):
        docs.extend(sorted(r["doc_id"] for r in get_store()._fetch_all(
            sa.select(_nd.doc_id).where(_nd.group_id == flow_id, _nd.node_key == node_key)) or []
            if r.get("doc_id")))
    for doc in dict.fromkeys(d for d in docs if d):
        loop = running_review_loop(flow_id, node_key, doc)
        if loop is not None:
            from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415

            if loop.get("run_id") and question_loop_wait.owns(loop["run_id"]):
                # parked for its questions — still locked, told apart from a working loop
                return "question_wait:" + loop["run_id"]
            return "review_loop:" + (loop.get("run_id") or "unknown")
    return None


def _loop_attempt(ai_run_id: Optional[str]) -> Optional[str]:
    store = get_store()
    if not ai_run_id or not store.table_exists("graph_attempt_runs"):
        return None
    row = store._fetch_one(
        sa.select(_x.attempt_id).where(_x.ai_run_id == ai_run_id)
        .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
    return row.get("attempt_id") if row else None


def running_review_loop(flow_id: str, node_key: str, doc_id: Optional[str]) -> Optional[dict]:
    """R4: latest loop of the current attempt, or a loop with owner evidence.
    Unknown attempts, a changing loop read and evidence errors fail closed. No writes.
    """
    if not doc_id or not review_loop_active(doc_id):
        return None
    loops = review_loops(doc_id)
    unstopped = [r for r in loops if r.get("current_stage") != STOPPED_LOOP_STAGE]
    if not unstopped:
        return {"run_id": None}
    run = run_store.active_run(flow_id)
    attempt = None
    if run:
        attempt = (run_store.active_attempt_id(run["run_id"], node_key)
                   or run_store.current_attempts(run["run_id"]).get(node_key))
    from flowgate.ai.invoke import service as ai_invoke_service  # noqa: PLC0415

    for loop in unstopped:
        loop_attempt = _loop_attempt(loop.get("run_id"))
        if loop is loops[0] and (attempt is None or loop_attempt is None or attempt == loop_attempt):
            return loop
        try:
            if ai_invoke_service.review_loop_owner(loop) is not None:
                return loop
        except Exception:  # noqa: BLE001 — unreadable ownership must retain protection
            _log.warning("review loop owner read failed run=%s doc=%s", loop.get("run_id"), doc_id, exc_info=True)
            return loop
        _log.info("review loop ignored run=%s doc=%s reason=%s", loop.get("run_id"), doc_id,
                  "not_latest" if loop is not loops[0] else "other_attempt")
    return None


def _node_ai_run_cause(flow_id: str, node_key: str) -> str:
    """Identify the execution after ai_working judged it active; preserve its SQL scope."""
    store = get_store()
    has_execs = store.table_exists("graph_attempt_runs")
    if has_execs:
        row = store._fetch_one(
            sa.select(_x.exec_id).select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _x.run_id)
            .join(tables.graph_node_attempts, _a.attempt_id == _x.attempt_id)
            .where(_r.group_id == flow_id, _a.node_key == node_key, _x.status.in_(("requested", "running")))
            .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
        if row:
            return "graph_exec:" + (row.get("exec_id") or "unknown")
    run = run_store.active_run(flow_id)
    if run:
        attempt = run_store.active_attempt_id(run["run_id"], node_key)
        if attempt and has_execs:
            row = store._fetch_one(
                sa.select(_x.exec_id)
                .where(_x.run_id == run["run_id"], _x.attempt_id == attempt,
                       _x.status.in_(("requested", "running")))
                .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
            if row:
                return "graph_exec:" + (row.get("exec_id") or "unknown")
        lease = db_leases.get(flow_id)
        if _lease_held(lease) and store._fetch_one(
                sa.select(_m.node_key).select_from(tables.graph_run_token_map)
                .join(tables.tokens, _t.token_id == _m.token_id)
                .where(_m.run_id == run["run_id"], _m.node_key == node_key, _t.ai_run_id == lease["run_id"])):
            row = store._fetch_one(
                sa.select(_x.exec_id).where(_x.ai_run_id == lease["run_id"])
                .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1)) if has_execs else None
            if row:
                return "graph_exec:" + (row.get("exec_id") or "unknown")
            return "group_lease:" + lease["run_id"]
    return "graph_exec:unknown"


# ── the review stage ─────────────────────────────────────────────────────────

def graph_owned(flow_id: str) -> bool:
    return read_ownership(flow_id).state == "graph"


def project_of(flow_id: str) -> Optional[str]:
    return (db_groups.get_by_id(flow_id) or {}).get("project_id")


def _module_of(flow_id: str) -> Optional[str]:
    parts = flow_id.split(".")
    return parts[1] if len(parts) > 2 and parts[1] != "none" else None


def _ai_node_in_review(run_row: dict, node_key: str, person_reviewed: bool = False) -> Optional[tuple[dict, str]]:
    """(the run revision's node row, its result) when the AI node is in review with a result. ``person_reviewed``
    (0083 WP-4): a person's work plan node whose card reviews its result too (``person_plan_reviewed``)."""
    row = next((r for r in run_store.node_runs(run_row["run_id"]) if r["node_key"] == node_key), None)
    if row is None or row["status"] != REVIEW_NODE_STATUS or not row.get("result_doc_id"):
        return None
    record = definition_store.revision(run_row["group_id"], int(run_row["revision_no"])) or {}
    node = next((n for n in record.get("nodes") or [] if n["node_key"] == node_key), None)
    if node is None:
        return None
    if not card_settings_ports.uses_ai(run_row["group_id"], node) and not (
            person_reviewed and person_plan_reviewed(run_row["group_id"], node)):
        return None
    return node, row["result_doc_id"]


def node_of_ai_run(flow_id: str, ai_run_id: str) -> Optional[tuple[dict, str]]:
    """The AI node of the Flow's active run that this AI run wrote the result of (its tokens carry the
    run id and were mapped to the node), when that node is in review: (node row, result doc id).

    the result must be the run's own — registered with one of those tokens, as their
    ``token_consumed`` records show (the evidence the run reconciliation binds from). A result someone else
    registered while the run went on (a person's, with the node's dispatch token) is not this run's to review
    or approve: None, and it waits for the card approval."""
    run_row = run_store.active_run(flow_id)
    if run_row is None or not ai_run_id:
        return None
    mapped = get_store()._fetch_all(
        sa.select(_m.node_key, _m.token_id).select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run_row["run_id"], _t.ai_run_id == ai_run_id))
    tokens: dict[str, list[str]] = {}
    for r in mapped or []:
        tokens.setdefault(r["node_key"], []).append(r["token_id"])
    for key, token_ids in tokens.items():
        found = _ai_node_in_review(run_row, key)
        if found is not None and _registered_with(flow_id, found[1], token_ids):
            return found
    return None


def _registered_with(flow_id: str, doc_id: str, token_ids: list[str]) -> bool:
    """``doc_id`` was registered with one of ``token_ids`` (their ``token_consumed`` records)."""
    return any(d["doc_id"] == doc_id for d in registered_documents(flow_id, token_ids))


def _lease_held(lease: Optional[dict]) -> bool:
    """An unexpired lease row (read only: the run reads that ask may sit inside a Flow guard, so the
    expired row is left for the lease's own recovery instead of being reclaimed here)."""
    if not lease or not lease.get("run_id") or not lease.get("expires_at"):
        return False
    try:
        expires = datetime.fromisoformat(str(lease["expires_at"]))
    except ValueError:
        return False
    return (expires if expires.tzinfo else expires.replace(tzinfo=timezone.utc)) > datetime.now(timezone.utc)


def node_ai_run_active(flow_id: str, node_key: str) -> bool:
    """Requested/running Graph executions keep the card working too: they use attempt leases,
    not the legacy group lease. Retain the group-lease check for ordinary document AI runs."""
    # Include an outstanding execution from an older attempt of this exact card.
    store = get_store()
    if store.table_exists("graph_attempt_runs") and store._fetch_one(
            sa.select(_x.exec_id).select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _x.run_id)
            .join(tables.graph_node_attempts, _a.attempt_id == _x.attempt_id)
            .where(_r.group_id == flow_id, _a.node_key == node_key, _x.status.in_(("requested", "running")))
            .limit(1)):
        return True
    run_row = run_store.active_run(flow_id)
    if run_row is None:
        return False
    attempt_id = run_store.active_attempt_id(run_row["run_id"], node_key)
    if attempt_id:
        from flowgate.flow.graph.ports import graph_execution_hooks
        counts = graph_execution_hooks.call("execution_wire", run_row["run_id"], flow_id, attempt_id) or {}
        if counts.get("running_execution_count", 0) or counts.get("requested_execution_count", 0):
            return True
    lease = db_leases.get(flow_id)
    if not _lease_held(lease):
        return False
    mapped = get_store()._fetch_one(
        sa.select(_m.node_key).select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run_row["run_id"], _m.node_key == node_key, _t.ai_run_id == lease["run_id"]))
    return mapped is not None


def node_of_result(flow_id: str, doc_id: Optional[str]) -> Optional[dict]:
    """The node of the Flow's active run whose result in review is ``doc_id`` (its node row): an AI node, or — 0083
    WP-4 — a person's work plan node whose card reviews its result (``person_plan_reviewed``), so the review stage
    approves a passed review of it and the node moves on as an AI card's does."""
    run_row = run_store.active_run(flow_id)
    row = run_store.node_run_by_result(run_row["run_id"], doc_id) if run_row and doc_id else None
    found = _ai_node_in_review(run_row, row["node_key"], person_reviewed=True) if row else None
    return found[0] if found else None


def person_plan_reviewed(flow_id: str, node: dict) -> bool:
    """WP-4: ``node`` is a work plan card a person writes whose card reviews its result (review count not 0).
    (L-2): for an assigned attempt, its current result review assignment's author is not an
    AI (any card kind). A pre-feature attempt of any card a person
    writes whose card has a result stage (run / test: ``fields.after_result``) and reviews it — no longer the work
    plan alone, so a person's run / test result takes its card's review as the plan's does."""
    from flowgate.flow.card.settings import fields, repository  # noqa: PLC0415 — the card's own settings

    found = _assigned_attempt_of(flow_id, node)
    if found is not None:
        from flowgate.ai.roles import assignment_store  # noqa: PLC0415

        latest = assignment_store.latest(found, "result_review")
        return latest is not None and latest.get("author") != "ai"
    if not node.get("node_key") or not repository.available() or card_settings_ports.uses_ai(flow_id, node):
        return False
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    return fields.after_result(kind, repository.values(flow_id, node["node_key"])) == fields.REVIEW


def open_node_of_token(token_rec: dict) -> Optional[tuple[str, dict]]:
    """(Flow, the run revision's node row) of the node a token was mapped to (``graph_run_token_map``:
    the node's dispatch token, and every token its AI start or a retry of it minted), while that run is
    its own Flow's active run and the node is still open; else None. The node row carries the node run's
    card run stage as ``run_stage``."""
    token_id, flow_id = token_rec.get("token_id"), token_rec.get("group_id")
    mapped = run_store.node_run_by_token(token_id) if token_id and flow_id else None
    if mapped is None:
        return None
    run_row = run_store.active_run(flow_id)
    if run_row is None or run_row["run_id"] != mapped["run_id"]:
        return None
    row = next((r for r in run_store.node_runs(run_row["run_id"]) if r["node_key"] == mapped["node_key"]), None)
    if row is None or row["status"] != OPEN_NODE_STATUS:
        return None
    record = definition_store.revision(flow_id, int(run_row["revision_no"])) or {}
    node = next((n for n in record.get("nodes") or [] if n["node_key"] == mapped["node_key"]), None)
    return (flow_id, {**node, "run_stage": row.get("stage")}) if node is not None else None


# ── the instruction stage ────────────────────────────

def instruction_node_of_ai_run(flow_id: str, ai_run_id: str) -> Optional[tuple[dict, dict]]:
    """(the run revision's node row, its node run) of the AI node of the Flow's active run that this AI run
    worked for (its tokens carry the run id and were mapped to the node) while that node is open in its
    card's instruction stage; else None."""
    run_row = run_store.active_run(flow_id)
    if run_row is None or not ai_run_id:
        return None
    mapped = get_store()._fetch_all(
        sa.select(_m.node_key).select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run_row["run_id"], _t.ai_run_id == ai_run_id))
    record = definition_store.revision(flow_id, int(run_row["revision_no"])) or {}
    for key in dict.fromkeys(r["node_key"] for r in mapped or []):
        row = next((r for r in run_store.node_runs(run_row["run_id"]) if r["node_key"] == key), None)
        if row is None or row["status"] != OPEN_NODE_STATUS or row.get("stage") != node_dispatch.INSTRUCTION_STAGE:
            continue
        node = next((n for n in record.get("nodes") or [] if n["node_key"] == key), None)
        if node is None:
            continue
        attempt_id = _assigned_attempt_of(flow_id, node)
        if attempt_id is not None:
            # (L-2): an assigned attempt's instruction stage, whoever executes the result
            from flowgate.ai.roles import assignment_store  # noqa: PLC0415

            if assignment_store.read(attempt_id, "instruction", 0) is not None:
                return node, row
            continue
        if card_settings_ports.uses_ai(flow_id, node):
            return node, row
    return None


def _assigned_attempt_of(flow_id: str, node: dict) -> Optional[str]:
    """the node's active attempt in the Flow's active run when it is an assigned one, else None."""
    from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415

    if not node.get("node_key") or not stage_assignment.enabled():
        return None
    run_row = run_store.active_run(flow_id)
    attempt_id = run_store.active_attempt_id(run_row["run_id"], node["node_key"]) if run_row else None
    return None if stage_assignment.is_legacy_attempt(attempt_id) else attempt_id


def registered_instructions(flow_id: str, run_id: str, node_key: str, doc_type: str) -> list[dict]:
    """The live documents of ``doc_type`` registered with the node's tokens in the run, the latest first."""
    docs = registered_documents(flow_id, run_store.token_ids(run_id, node_key))   # in registration order
    wanted = str(doc_type or "").strip().upper()
    return [d for d in reversed(docs) if str(d.get("type_code") or "").strip().upper() == wanted
            and d.get("status") != "cancelled" and not d.get("superseded_by")]


def start_result_stage(flow_id: str, run_id: str, node_key: str, instruction_doc_id: Optional[str],
                       issued_to: str, attempt_id: Optional[str] = None, defer: Optional[list] = None,
                       idle_ok: bool = False) -> None:
    """``idle_ok``: an idle run takes it too — only under ``person_hold``."""
    node_dispatch.start_result_stage(flow_id, run_id, node_key, instruction_doc_id, issued_to, project_of(flow_id),
                                     attempt_id=attempt_id, defer=defer, idle_ok=idle_ok)


def instruction_stage_failed(flow_id: str, run_id: str, node_key: str, attempt_id: Optional[str] = None) -> None:
    node_dispatch.instruction_stage_failed(flow_id, run_id, node_key, project_of(flow_id), attempt_id=attempt_id)


def attempt_of_ai_run(run: dict) -> Optional[str]:
    """the attempt the AI run's Graph execution was made for (None: no Graph execution)."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415
    return graph_execution_hooks.call("execution_attempt", run.get("graph_exec_id"))


def attempt_owns(run_id: str, node_key: str, attempt_id: Optional[str], operation: str) -> bool:
    """that attempt is still the node's active one and may write (a refusal is recorded)."""
    return node_dispatch.attempt_owns(run_id, node_key, attempt_id, operation)


def attempt_hold(run_id: str, node_key: str, attempt_id: Optional[str], operation: str):
    """``attempt_owns`` judged under the Stop gate's shared hold, kept for the ``with`` body (an automatic
    approval and its commits). Yields whether the body may go on."""
    return node_dispatch.attempt_hold(run_id, node_key, attempt_id, operation)


def active_run_id(flow_id: str) -> Optional[str]:
    run_row = run_store.active_run(flow_id)
    return run_row["run_id"] if run_row else None


def invalidated_documents(flow_id: str, node_key: str) -> set[str]:
    """(TR question 440: kept as history, never the new attempt's evidence): the documents registered
    (new or edit) with the tokens of the node's invalidated attempts in the Flow's active run — an attempt a Stop, a
    lost lease or a failed worktree ended — and with none of the node's live tokens. A node opened again never takes
    them as its instruction, its approval or its result."""
    if not node_key or not get_store().table_exists("graph_node_attempts"):
        return set()
    run_row = run_store.active_run(flow_id)
    if run_row is None:
        return set()
    tokens = run_store.invalidated_token_ids(run_row["run_id"], node_key)
    if not tokens:
        return set()
    old = {d["doc_id"] for d in registered_documents(flow_id, tokens)}
    live = run_store.token_ids(run_row["run_id"], node_key)
    stale = old - {d["doc_id"] for d in registered_documents(flow_id, live)} if live and old else old
    stale = run_documents.without_taken_over(flow_id, run_row["run_id"], node_key, tokens, stale)
    from flowgate.flow.graph.time_machine.rejection_store import without_carried
    return without_carried(flow_id, node_key, stale)


# ── the question wait ────────────────────────────────────

def ai_run_record(ai_run_id: str) -> Optional[dict]:
    """An ended AI run as its durable row tells it, with the Graph execution it ran for (``graph_exec_id``) and, for a
    review loop, its loop row (``document_review_loop``); None when no row was written."""
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs  # noqa: PLC0415

    row = db_runs.get(ai_run_id) if ai_run_id else None
    if not row:
        return None
    found = get_store()._fetch_one(
        sa.select(_x.exec_id).where(_x.ai_run_id == ai_run_id)
        .order_by(_x.created_at.desc()).limit(1)) if get_store().table_exists("graph_attempt_runs") else None
    return {**row, "run_id": ai_run_id, "graph_exec_id": (found or {}).get("exec_id"),
            "document_review_loop": review_loop_row(ai_run_id)}


RETRYABLE_WRITE_FAILURES = ("no_result", "question_pending")     # T-A1: an asking writer's end is no failure


def no_result_node_of_ai_run(flow_id: str, ai_run_id: str) -> Optional[tuple[dict, dict]]:
    """(the run revision's node row, its node run) of the AI node of the Flow's active run whose active attempt's
    latest execution is ``ai_run_id``'s result write and ended with no result (``write_failure`` ``no_result``, or
    T-A1 ``question_pending``: it asked and ended before its result)."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    run_row = run_store.active_run(flow_id)
    if run_row is None or not ai_run_id or not get_store().table_exists("graph_attempt_runs"):
        return None
    found = get_store()._fetch_one(
        sa.select(_a.node_key, _a.attempt_id).select_from(tables.graph_attempt_runs)
        .join(tables.graph_node_attempts, _a.attempt_id == _x.attempt_id)
        .where(_x.run_id == run_row["run_id"], _x.ai_run_id == ai_run_id, _x.kind == "write", _a.status == "active"))
    if found is None:
        return None
    latest = get_store()._fetch_one(
        sa.select(_x.ai_run_id).where(_x.attempt_id == found["attempt_id"])
        .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
    if (latest or {}).get("ai_run_id") != ai_run_id:
        return None
    row = next((r for r in run_store.node_runs(run_row["run_id"]) if r["node_key"] == found["node_key"]), None)
    if row is None or graph_execution_hooks.call("write_failure", row) not in RETRYABLE_WRITE_FAILURES:
        return None
    node = node_of_key(flow_id, found["node_key"])
    return (node, row) if node is not None else None


def node_of_key(flow_id: str, node_key: str) -> Optional[dict]:
    """The node row of the Flow's active run revision with this key."""
    run_row = run_store.active_run(flow_id)
    if run_row is None:
        return None
    record = definition_store.revision(flow_id, int(run_row["revision_no"])) or {}
    return next((n for n in record.get("nodes") or [] if n["node_key"] == node_key), None)


def nodes_of_ai_run(flow_id: str, ai_run_id: str) -> list[dict]:
    """The node rows of the Flow's active run revision this AI run worked for (its tokens were mapped to them)."""
    run_row = run_store.active_run(flow_id)
    if run_row is None or not ai_run_id:
        return []
    keys = sorted(run_store.nodes_of_ai_runs(run_row["run_id"], [ai_run_id]))
    return [n for n in (node_of_key(flow_id, k) for k in keys) if n is not None]


def review_loop_row(ai_run_id: str) -> Optional[dict]:
    row = db_review_loops.get(ai_run_id)
    return dict(row) if row else None


def review_loop_active(doc_id: str) -> bool:
    """A document review loop is still working on ``doc_id`` (not stopped)."""
    if not get_store().table_exists("ai_invoke_document_review_loops"):
        return False
    return any(r.get("current_stage") != STOPPED_LOOP_STAGE for r in db_review_loops.list_by_document(doc_id) or [])


# ── a lost run-end stage ─────────────────────────

def node_runs(run_id: str) -> list[dict]:
    return run_store.node_runs(run_id)


def _node_ai_runs(flow_id: str, run_id: str, node_key: str) -> list[tuple[str, dict]]:
    """(token id, ended AI run record) of the node's live tokens that carry an AI run, mapping order.

    (NR the earlier change A-4): the durable row (``ai_invoke_runs``) has no
    ``action_scope``, so the record takes the one of the token the AI start minted for that run — the reconciliation's
    ``stage_ai_run`` / ``result_ai_run`` read it, and without it they found no run and every reconciliation returned."""
    out = []
    for token_id in run_store.token_ids(run_id, node_key):
        named = sa.null() if token_id is None else _t.token_id == token_id    # ``== None`` would be IS NULL
        found = get_store()._fetch_one(sa.select(_t.ai_run_id, _t.action_scope).where(named))
        record = ai_run_record((found or {}).get("ai_run_id")) if found and found.get("ai_run_id") else None
        if record is not None and record.get("group_id") == flow_id:
            out.append((token_id, {**record, "action_scope": record.get("action_scope") or found.get("action_scope")}))
    return out


def _work_run(record: dict) -> bool:
    return record.get("mode") == "single" and not record.get("document_review_loop")


def is_result_writer(run: dict) -> bool:
    """an edit of the pre-created report is a result writer only through its own
    result execution. Ordinary edits, review-loop reworks and foreign ledgers never qualify.
    The callers still require the writer's consumed result, clean end and active-attempt fence.
    """
    if run.get("action_scope") == "new":
        return True
    if run.get("action_scope") != "edit" or not _work_run(run) or not run.get("graph_exec_id"):
        return False
    row = get_store()._fetch_one(
        sa.select(_x.ai_run_id, _x.kind, _x.assignment_stage, _r.group_id).select_from(tables.graph_attempt_runs)
        .join(tables.graph_runs, _r.run_id == _x.run_id).where(_x.exec_id == run["graph_exec_id"]))
    return bool(row and row["ai_run_id"] == run.get("run_id") and row["group_id"] == run.get("group_id")
                and row["kind"] == "write" and row.get("assignment_stage") == "result")


def result_ai_run(flow_id: str, run_id: str, node_key: str, doc_id: str) -> Optional[dict]:
    """The latest result writer (new or ledger-bound report edit) that registered ``doc_id`` with its own token (its durable row,
    ``ai_run_record``), or None — a result a person registered has none."""
    found = None
    for token_id, record in _node_ai_runs(flow_id, run_id, node_key):
        if _work_run(record) and is_result_writer(record) and _registered_with(flow_id, doc_id, [token_id]):
            found = record
    return found


def stage_ai_run(flow_id: str, run_id: str, node_key: str) -> Optional[dict]:
    """The latest single AI run of the node's live tokens that is no review loop (its instruction stage's writer while the
    node is open in that stage), or None."""
    found = None
    for _token_id, record in _node_ai_runs(flow_id, run_id, node_key):
        if _work_run(record) and record.get("action_scope") in ("new", "edit"):
            found = record
    return found


def review_loops(doc_id: str) -> list[dict]:
    """The document review loops of ``doc_id``, the latest first (started, then created)."""
    if not get_store().table_exists("ai_invoke_document_review_loops"):
        return []
    rows = [dict(r) for r in db_review_loops.list_by_document(doc_id) or []]
    return sorted(rows, key=lambda r: (str(r.get("started_at") or ""), str(r.get("created_at") or "")), reverse=True)


def settle_graph_run(flow_id: str) -> None:
    """The Flow's Graph run is judged again: running while the review its card stage started
    works, idle when nothing works any more. Never raises (a failure only skips it, as before a run read)."""
    from flowgate.flow.graph.engine.run import service as run_service  # noqa: PLC0415 — the run stack on use

    try:
        run_service.settle_if_needed(flow_id, project_of(flow_id))
    except Exception:  # noqa: BLE001 — the stage's own end is not failed by the run's judgement
        _log.warning("graph run settle after the card stage failed flow=%s", flow_id, exc_info=True)


# ── a person's work plan result ────────────────────

def active_run(flow_id: str) -> Optional[dict]:
    return run_store.active_run(flow_id)


def node_run(run_id: str, node_key: str) -> Optional[dict]:
    return next((r for r in run_store.node_runs(run_id) if r["node_key"] == node_key), None)


def active_attempt_id(run_id: str, node_key: str) -> Optional[str]:
    return run_store.active_attempt_id(run_id, node_key)


def run_issuer(run_row: dict) -> str:
    """The Graph run's issuer (its starter), as a node dispatch issues an AI card's run to it
    (``node_dispatch.dispatch_document``) — never the author of the result: the actor of the run's automatic approvals,
    and the authority of a person's work plan result's. the earlier change the earlier implementation (B-4, Q #511 o3): an AI card's
    are made under the server's automatic approval authority instead (``approve`` ``AUTOMATION``)."""
    return run_row.get("started_by") or ""


def person_stage_open(flow_id: str, run_row: dict) -> bool:
    """The run may take a person's result stage (its review's start, its automatic approval): running, paused or idle
    — on the conditions ``wake_graph_run`` wakes an idle run on: not stopped (``idle_reason`` stopped), and no Time
    Machine operation unfinished. A stopping run takes nothing."""
    return _person_stage_refusal(flow_id, run_row) is None


def _person_stage_refusal(flow_id: str, run_row: Optional[dict]) -> Optional[str]:
    """Why the run may not take a person's result stage now (``person_stage_open``), or None."""
    from flowgate.flow.graph.time_machine.operation import busy  # noqa: PLC0415
    from flowgate.workspace.project.repository.groups import is_archived

    if is_archived(flow_id):
        return "flow_archived"
    if run_row is None:
        return "run_not_active"
    status = run_row.get("status")
    if status not in (run_store.RUNNING, run_store.PAUSED, run_store.IDLE):
        return "run_" + str(status)
    if status == run_store.IDLE and run_row.get("idle_reason") == "stopped":
        return "run_stopped"
    return "time_machine_in_progress" if busy(flow_id) else None


def person_hold(flow_id: str, run_id: str, node_key: str, attempt_id: Optional[str], operation: str):
    """WP-4: a person's result stage — its review's start, its automatic approval — judged as ``attempt_hold``
    judges the run-end stage, under the Stop gate's shared hold kept for the ``with`` body (the approval's transition, its
    TR hook and its Graph contact; the review's request), with an idle run taken too (Q439: a person's own step) and the
    stage's conditions judged again under that hold: ``run_id`` still the Flow's active run, not stopped, no Time Machine
    operation unfinished (``person_stage_open``). A Stop and a Time Machine rewind take the gate exclusively, so they commit
    before the judgement — which then refuses — or after the body. Yields whether the body may go on; a refusal is
    recorded (operation ``operation``)."""
    def closed() -> Optional[str]:
        active = run_store.active_run(flow_id)
        if active is None or active["run_id"] != run_id:
            return "run_not_active"
        return _person_stage_refusal(flow_id, active)

    return node_dispatch.attempt_hold(run_id, node_key, attempt_id, operation, idle_ok=True, also=closed)


def attempt_node(attempt_id: Optional[str]) -> Optional[tuple[str, str]]:
    """(run id, node key) of a node attempt, or None."""
    if not attempt_id or not get_store().table_exists("graph_node_attempts"):
        return None
    row = get_store()._fetch_one(sa.select(_a.run_id, _a.node_key).where(_a.attempt_id == attempt_id))
    return (row["run_id"], row["node_key"]) if row else None


def submission_judged(doc_id: str) -> bool:
    """A review verdict already answers the document's current submission: the latest review of its current revision
    — unless that was an ``issues`` the document was rejected for (its ``rejection_history`` names the review) and the
    document was put back in review since (``mark_revised``): that is a new submission of the same revision. A review
    row's revision is its round revision (``document_review_rounds.round_revision``), compared with the document's."""
    from flowgate.workspace.document.repository import document_review_rounds as db_rounds  # noqa: PLC0415
    from flowgate.workspace.document.repository import document_reviews as db_reviews  # noqa: PLC0415
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415
    from flowgate.ai.invoke.engine import review as v01_review  # noqa: PLC0415
    from flowgate.flow.workflow.pipeline.service import parse_rejection_history  # noqa: PLC0415

    doc = db_documents.get_by_id(doc_id) or {}
    revision = db_rounds.round_revision(doc)
    reviews = [r for r in db_reviews.list_by_doc(doc_id) or [] if int(r.get("revision_no") or 0) == revision]
    if not reviews:
        return False
    latest = max(reviews, key=lambda r: int(r.get("id") or 0))
    if str(latest.get("verdict") or "").lower() != "issues":
        return True                                 # passed or held: decided (a person approves what is left)
    slot = {"doc_id": doc_id, "rejection_history": parse_rejection_history(doc.get("rejection_history"))}
    resubmitted = (v01_review._review_already_rejected(latest, slot, None)
                   and doc.get("doc_review_status") != "rejected")
    return not resubmitted


def revision_reviewed(doc_id: str, revision_no: int) -> bool:
    """some review row (``document_reviews``) answers exactly this revision of the document —
    whatever its verdict, and whether or not its ``issues`` was turned into a rejection and the document put back in
    review since (unlike ``submission_judged``, which counts such a resubmission as a new submission)."""
    from flowgate.workspace.document.repository import document_reviews as db_reviews  # noqa: PLC0415

    return db_reviews.get_latest_for_revision(doc_id, int(revision_no)) is not None


def submission_passed(doc_id: str) -> bool:
    """WP-4: the latest review of the document's current revision passed it — a pass of an older revision (the
    document revised in place while its review worked) does not answer the current submission. The current revision is
    the round revision (``document_review_rounds.round_revision``) the review rows record: a scenario anchor's pass
    answers the scenario as it was reviewed, never a later change of it."""
    return passed_round(doc_id) is not None


def passed_round(doc_id: str) -> Optional[int]:
    """The review round of the pass that answers the document's current submission (``submission_passed``): the
    ``revision_no`` of that pass row (``document_review_rounds.round_revision``), or None when there is no such pass.

    An approval made on the pass pins this round (``assigned.approve_for``), never the document's round read again
    later: a scenario change between this read and the approval is a round the pass does not answer, and the
    approval is refused instead of being made on it."""
    from flowgate.workspace.document.repository import document_review_rounds as db_rounds  # noqa: PLC0415
    from flowgate.workspace.document.repository import document_reviews as db_reviews  # noqa: PLC0415
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415

    revision = db_rounds.round_revision(db_documents.get_by_id(doc_id) or {})
    reviews = [r for r in db_reviews.list_by_doc(doc_id) or [] if int(r.get("revision_no") or 0) == revision]
    latest = max(reviews, key=lambda r: int(r.get("id") or 0)) if reviews else {}
    return int(latest["revision_no"]) if str(latest.get("verdict") or "").lower() == "pass" else None


def explicit_request():
    """The span of a person's explicit review request (Q439, ``graph_execution_hooks.explicit_request``): a review hop
    requested inside it is also taken on an idle run, which it takes back to running."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    return graph_execution_hooks.explicit_request()


def instruction_node_of_document(flow_id: str, doc_id: str) -> Optional[tuple[dict, dict]]:
    """The active instruction stage owning this document; result stages cannot consume this review."""
    run = run_store.active_run(flow_id)
    if run is None or not doc_id:
        return None
    record = definition_store.revision(flow_id, int(run["revision_no"])) or {}
    for row in run_store.node_runs(run["run_id"]):
        if row.get("stage") != "instruction" or row.get("status") != OPEN_NODE_STATUS or row.get("instruction_doc_id") != doc_id:
            continue
        node = next((n for n in record.get("nodes") or [] if n["node_key"] == row["node_key"]), None)
        if node:
            return node, row
    return None


def write_failure(row: dict) -> Optional[str]:
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    return graph_execution_hooks.call("write_failure", row)
