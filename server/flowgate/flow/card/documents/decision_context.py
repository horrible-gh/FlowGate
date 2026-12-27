"""Current card context, authority and scoped journaled rejection preconditions.

This module does not rewind, integrate code, cancel workers or start a run.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.account.identity.repository import users
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.engine import engine_router, graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.card.documents import lines, slots
from flowgate.flow.card.settings import repository as settings_store
from flowgate.flow.card.settings.runtime import run_reads
from flowgate.flow.card.settings.review import stage as review_stage
from flowgate.flow.card.settings.review.report_baseline import fingerprint
from flowgate.flow.graph.run import editing
from flowgate.flow.card.documents import decision_repository as repository

_x = tables.graph_attempt_runs.c
_r = tables.graph_runs.c
_a = tables.graph_node_attempts.c


def refuse(code, **params):
    raise GraphApiError(409, code, params, message=code.replace("_", " "))


def permissions(user_id):
    # Same actual action authority as the existing document approve/reject routes;
    # project write alone and client-supplied actor/admin flags never grant approval.
    from flowgate.flow.workflow.pipeline.routes import _get_user_permissions
    user = users.get_by_id(user_id)
    if not user or not user.get("is_active"):
        return set()
    return _get_user_permissions(user)


def authorize(user_id, group, action):
    envelope.authorize(user_id, group, "write")
    if "document." + action not in permissions(user_id):
        raise GraphApiError(403, "document_decision_forbidden", {"action": action},
                            message="Document decision permission is required.")


def current(flow_id, node_key):
    run = run_store.current_run(flow_id)
    revision_no = run["revision_no"] if run else None
    definition = definition_store.revision(flow_id, revision_no) if run else definition_store.draft(flow_id)
    if definition is None and not run:
        revision_no = definition_store.latest_revision_no(flow_id)
        definition = definition_store.revision(flow_id, revision_no) if revision_no else None
    node = next((n for n in (definition or {}).get("nodes", []) if n["node_key"] == node_key), None)
    if node is None:
        raise GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key})
    rows = run_store.node_runs(run["run_id"]) if run else []
    node_run = next((r for r in rows if r["node_key"] == node_key), None)
    attempt = run_store.current_attempts(run["run_id"]).get(node_key) if run else None
    context = {"run_id": run["run_id"] if run else None, "attempt_id": attempt,
               "graph_revision_no": revision_no,
               "draft_version": definition.get("draft_version") if not run else None,
               "settings_version": settings_store.settings_version(flow_id, node_key)}
    docs = {}
    for slot in slots.approval_slots(node.get("node_type"), node.get("doc_type")):
        line = lines.line_document(flow_id, node_key, slot.slot, node.get("node_type"), node.get("doc_type"))
        doc = (line or {}).get("document")
        if doc and (doc.get("group_id") != flow_id or not lines.legacy.is_alive(doc, flow_id)):
            refuse("document_slot_mismatch", slot=slot.slot)
        docs[slot.slot] = doc
    from flowgate.flow.graph.time_machine import rejection_store
    context['recovery_generation'] = rejection_store.generation(flow_id, node_key)
    context["documents"] = {slot: ({**fingerprint(doc), "doc_review_status": doc.get("doc_review_status")}
                                    if doc else None) for slot, doc in docs.items()}
    return node, node_run, context, docs


def require_editable(flow_id, node_key, docs, *, recovery_operation=None):
    graph_service.require_writable(flow_id)
    engine_router.require_graph_editable(flow_id, engine_router.read_ownership(flow_id))
    if recovery_operation is None:
        editing.require_settings_editable(flow_id)
    else:
        from flowgate.flow.graph.time_machine import operation
        if any(op['operation_id'] != recovery_operation for op in operation._unfinished(flow_id)):
            refuse('graph_time_machine_in_progress', flow_id=flow_id)
    if not repository.available():
        refuse("document_decisions_unavailable")
    store = get_store()
    busy = store._fetch_one(
        sa.select(_x.exec_id).select_from(tables.graph_attempt_runs)
        .join(tables.graph_runs, _r.run_id == _x.run_id)
        .join(tables.graph_node_attempts, _a.attempt_id == _x.attempt_id)
        .where(_r.group_id == flow_id, _a.node_key == node_key, _x.status.in_(('requested', 'running'))).limit(1))
    if busy or run_reads.node_running(flow_id, node_key) or any(
            review_stage.ai_working(flow_id, node_key, doc["doc_id"]) for doc in docs.values() if doc):
        refuse("document_decision_locked", flow_id=flow_id, node_key=node_key, reason="card_ai_working")


def require_rejection_safe(flow_id, node_key, docs):
    """Assess the exact dependency scope before a badge can change."""
    from flowgate.flow.graph.time_machine import document_rejection
    return document_rejection.assess(flow_id, node_key, docs)
