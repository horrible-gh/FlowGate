"""Read an execution-history snapshot using existing stores.

Call under the Flow guard for a deciding read. No Git, Canvas draft, mutations,
settle, reconciliation or latest-revision adoption happen here.

's durable operation/event contract: graph_run_status_changed events with
cause=graph_time_machine, payload.operation_id and payload.operation_status.
started/partial_failed remain blocking until that SAME operation is completed
or blocked (Git compensation succeeded). A different completed operation cannot
clear a prior partial failure. Its full recovery journal is the earlier implementation's concern.
"""
from __future__ import annotations

import json

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.report.reflection import store as reflections
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import CHAT_WORK_PALETTE_ID, Graph, GraphEdge
from flowgate.flow.graph.projection.graph_projector import to_graph_node
from flowgate.flow.graph.store import definition_store, run_store

from flowgate.flow.graph.time_machine.impact import Snapshot

OPERATION_CAUSE = "graph_time_machine"

_w = tables.workflow_events.c
_v = tables.graph_run_events.c
_r = tables.graph_runs.c
_x = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_s = tables.git_merge_session.c
_l = tables.tr_commit_ledger.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _documents(flow_id: str, current_ids: set[str]) -> list[dict]:
    # Same durable authorship rule as registered_document_attempt: the latest
    # mapped new/edit registration wins. Review tokens never reattribute a doc.
    mapped = run_store.authoring_token_map(flow_id)
    seen, out = set(), []
    for event in run_store._all(
            sa.select(_w.metadata).where(_equals(_w.group_id, flow_id), _w.event_type == "token_consumed")
            .order_by(_w.id.desc())):
        try:
            data = json.loads(event.get("metadata") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        owner = mapped.get(data.get("token_id"))
        doc_id = data.get("doc_id")
        if owner and isinstance(doc_id, str) and doc_id and doc_id not in seen:
            seen.add(doc_id)
            if owner["attempt_id"] in current_ids:
                out.append({"doc_id": doc_id, "attempt_id": owner["attempt_id"],
                            "node_key": owner["node_key"], "stage": owner.get("stage")})
    return out


def _direct_commits(flow_id: str, chat_cards: set[str]) -> list[dict]:
    """The commits a card made straight on a branch, still in the source, newest first: its reflections of ``work``
    that are neither the result of an attempt nor in the ledger (those come with a merge or a document's approval).
    Everything a card of ``chat_cards`` holds was made so: its attempt and its ledger row name the last of them."""
    if not reflections.available():
        return []
    rows = [r for r in reflections.group_rows(flow_id) if r["commit_kind"] == "work" and r["node_key"]
            and not r["replaced_by_sha"] and not r["removed_at"]]
    if not rows:
        return []
    known = {r["sha"] for r in run_store._all(
        sa.select(_a.result_commit.label("sha")).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id).where(_r.group_id == flow_id))}
    known |= {r["sha"] for r in run_store._all(sa.select(_l.commit_sha.label("sha")).where(_l.group_id == flow_id))}
    return [{key: r[key] for key in ("node_key", "attempt_id", "commit_sha")} for r in rows
            if r["node_key"] in chat_cards or r["commit_sha"] not in known]


def incomplete_operations(flow_id: str) -> list[dict]:
    latest = {}
    for event in run_store._all(
            sa.select(_v.run_id, _v.event_seq, _v.payload_json).select_from(tables.graph_run_events)
            .join(tables.graph_runs, _r.run_id == _v.run_id)
            .where(_r.group_id == flow_id, _v.event_type == "graph_run_status_changed", _v.cause == OPERATION_CAUSE)
            .order_by(_v.created_at, _v.run_id, _v.event_seq)):
        try:
            data = json.loads(event["payload_json"])
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        # Malformed operation events fail closed too; never overwrite one with
        # another unrelated event which happens to lack an operation ID.
        operation_id = data.get("operation_id") or f"{event['run_id']}:{event['event_seq']}"
        latest[operation_id] = {"operation_id": operation_id, "run_id": event["run_id"],
                                "status": data.get("operation_status") or "unknown"}
    return [latest[k] for k in sorted(latest)
            if latest[k]["status"] not in ("completed", "blocked")]


def read_snapshot(flow_id: str) -> Snapshot:
    snapshot = Snapshot(flow_id)
    if not run_store.available():
        return snapshot
    run = run_store.active_run(flow_id)
    if run is None:
        # Pre-151 completed runs released active_group_id, yet still own results.
        history, _total = run_store.list_runs(flow_id, 1, 0)
        run = history[0] if history else None
    snapshot.run = run
    snapshot.busy_runs = run_store._all(
        sa.select(_r.run_id, _r.status)
        .where(_r.group_id == flow_id, _r.status.in_(["running", "paused", "stopping", "stopped"]))
        .order_by(_r.run_id))
    snapshot.executions = run_store._all(
        sa.select(_x.exec_id, _x.attempt_id, _x.run_id, _x.status).select_from(tables.graph_attempt_runs)
        .join(tables.graph_runs, _r.run_id == _x.run_id)
        .where(_r.group_id == flow_id, _x.status.in_(["requested", "running"])).order_by(_x.exec_id))
    snapshot.integrations = run_store._all(
        sa.select(_a.attempt_id, _a.node_key, _a.run_id, _a.integration_status)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.integration_status.in_(["pending", "integrating"]))
        .order_by(_a.attempt_id))
    sessions = run_store._all(
        sa.select(tables.git_merge_session).where(_equals(_s.group_id, flow_id), _s.status == "open")
        .order_by(_s.merge_id))
    snapshot.conflict_sessions = [
        {"merge_id": s["merge_id"], "attempt_id": git_integration.session_context(s).get("attempt_id")}
        for s in sessions if git_integration.session_kind(s) == git_integration.SESSION_KIND_GRAPH_ATTEMPT_MERGE]
    snapshot.incomplete_operations = incomplete_operations(flow_id)
    if run is None:
        return snapshot
    run_id = run["run_id"]
    snapshot.nodes = run_store.node_runs(run_id)
    current_ids = set(run_store.current_attempts(run_id).values())
    snapshot.attempts = [r for r in run_store._all(
        sa.select(tables.graph_node_attempts).where(_a.run_id == run_id, _a.status.in_(["active", "ended"]))
        .order_by(_a.node_key, _a.created_at, _a.attempt_id)) if r["attempt_id"] in current_ids]
    # Keep durable preparation evidence after worktree cleanup. Absence is only
    # established when the journal is readable; malformed history fails closed.
    prepared, readable = set(), True
    for event in run_store._all(
            sa.select(_v.payload_json).where(_v.run_id == run_id, _v.event_type == "graph_run_status_changed",
                                             _v.cause == "attempt_workspace")):
        try:
            data = json.loads(event["payload_json"])
        except (TypeError, ValueError):
            readable = False
            continue
        if not isinstance(data, dict) or not data.get("attempt_id"):
            readable = False
            continue
        prepared.add(data["attempt_id"])
    for attempt in snapshot.attempts:
        attempt["workspace_prepared"] = (
            True if attempt["attempt_id"] in prepared else False if readable else None)
    for number in sorted({run["revision_no"], *(a["revision_no"] for a in snapshot.attempts)}):
        stored = definition_store.revision(flow_id, number)
        if stored is not None:
            record = subflow.expand(stored)                  # the graph the run took
            if number == run["revision_no"]:
                snapshot.subflow_starts = {key: frame.start for key, frame in subflow.frames(stored["nodes"]).items()
                                           if frame.whole}
            snapshot.revisions[number] = Graph(
                nodes=tuple(to_graph_node(n) for n in record["nodes"]),
                edges=tuple(GraphEdge(e["edge_id"], e["source"], e["target"], e.get("condition"))
                            for e in record["edges"]))
    snapshot.ledger_rows = run_store._all(
        sa.select(_l.id, _l.group_id, _l.doc_id, _l.attempt_id, _l.node_key, _l.state, _l.commit_sha, _l.skip_reason)
        .where(_l.group_id == flow_id, _l.attempt_id.is_not(None)).order_by(_l.id))
    snapshot.documents = _documents(flow_id, current_ids)
    snapshot.direct_commits = _direct_commits(flow_id, {
        node.key for graph in snapshot.revisions.values() for node in graph.nodes
        if node.palette_item_id == CHAT_WORK_PALETTE_ID})
    from flowgate.delivery.gate.decisions import rounds
    graph = snapshot.revisions.get(run["revision_no"])
    gates = {n.key for n in graph.nodes if n.node_type == "gate"} if graph else set()
    snapshot.gate_jobs = rounds.unfinished(flow_id)
    snapshot.gate_decisions = rounds.impact_entries(flow_id, gates)
    return snapshot
