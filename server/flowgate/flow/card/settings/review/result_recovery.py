"""provenance for an explicit review of a legacy result with a lost handoff.

Never reconstruct an ai_invoke_runs row or its outcome. The immutable attempt,
writer execution and consumed token prove attribution; a new real review supplies
the missing judgement. No read/reconcile path calls this module.
"""
from datetime import datetime

import sqlalchemy as sa
from fastapi import HTTPException

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.card.settings.runtime import run_reads, run_steps
from flowgate.flow.card.settings.stages import assignment as stages

_x = tables.graph_attempt_runs.c
_m = tables.graph_run_token_map.c
_t = tables.tokens.c
_review = tables.document_reviews.c


def _refuse(reason):
    raise HTTPException(409, detail={"code": "result_recovery_refused", "reason": reason})


def _stamp(value):
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError("ambiguous timestamp")
    return parsed


def verify(flow_id, run, row, attempt, writer, doc, node):
    """Read only, inside the Flow guard. Only untouched, initially submitted legacy results.

    Current run-id lookup is deliberately absent: that row may now be another
    group's execution. Revision changes and existing reviews need their normal
    intervention path, rather than an inferred historical submission.
    """
    origin = doc.get("origin_ai_run_id")
    if (doc.get("group_id") != flow_id or doc.get("project_id") != run_reads.project_of(flow_id)
            or doc.get("status") == "cancelled" or doc.get("superseded_by")
            or int(doc.get("revision_no") or 0) != 0
            or doc.get("doc_review_status") not in ("pending_review", "revised")
            or not origin or not origin.startswith("aiv_") or not stages.card_lines.has_body(doc)):
        _refuse("document_basis_unverified")
    if (run.get("active_group_id") != flow_id or attempt.get("status") != "active"
            or attempt.get("run_id") != run["run_id"] or attempt.get("node_key") != row["node_key"]
            or run_reads.active_attempt_id(run["run_id"], row["node_key"]) != attempt["attempt_id"]
            or row.get("status") != "review" or row.get("result_doc_id") != doc["doc_id"]):
        _refuse("attempt_basis_unverified")
    if row["node_key"] in run_steps.held_nodes(flow_id) or run_reads.node_running(flow_id, row["node_key"]):
        _refuse("card_busy_or_held")
    line = stages.card_lines.line_document(flow_id, row["node_key"], "report", node.get("node_type"), node.get("doc_type"))
    if not line or line.get("doc_id") != doc["doc_id"]:
        _refuse("slot_basis_unverified")
    db = get_store()
    # ``== None`` would be IS NULL: a missing value matches no row.
    exec_id, attempt_id = writer.get("intent_exec_id"), attempt["attempt_id"]
    intended = sa.null() if exec_id is None else _x.exec_id == exec_id
    execution = db._fetch_one(sa.select(tables.graph_attempt_runs).where(intended))
    if (not execution or execution.get("attempt_id") != attempt["attempt_id"]
            or execution.get("run_id") != run["run_id"] or execution.get("kind") != "write"
            or execution.get("status") != "ended" or execution.get("ai_run_id") != origin
            or execution.get("assignment_stage") != stages.RESULT or execution.get("assignment_seq") != 0
            or writer.get("actor") != stages.AI or writer.get("stage_state") not in (stages.ACTIVE, stages.DONE)
            or writer.get("run_id") != run["run_id"] or writer.get("node_key") != row["node_key"]):
        _refuse("writer_basis_unverified")
    if db._fetch_one(sa.select(_review.id).where(_review.doc_id == doc["doc_id"]).limit(1)):
        _refuse("review_history_present")
    if db._fetch_one(
            sa.select(_x.exec_id)
            .where(_x.attempt_id == attempt_id,
                   sa.or_(_x.kind != "write", _x.status.in_(("requested", "running")))).limit(1)):
        _refuse("execution_history_requires_intervention")
    of_attempt = sa.null() if attempt_id is None else _m.attempt_id == attempt_id
    tokens = db._fetch_all(
        sa.select(_t.token_id, _t.provider_id, _t.created_at, _t.consumed_at, _t.revoked_at, _t.project, _t.group_id,
                  _t.action_scope, _t.ai_run_id)
        .select_from(tables.graph_run_token_map).join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run["run_id"], _m.node_key == row["node_key"], of_attempt, _m.stage == "result")) or []
    proven = []
    for token in tokens:
        if (token.get("project") != doc["project_id"] or token.get("group_id") != flow_id
                or token.get("action_scope") != "new" or token.get("ai_run_id") != origin
                or not token.get("consumed_at") or token.get("revoked_at")
                or not token.get("provider_id") or token.get("provider_id") != writer.get("provider_id")):
            continue
        try:
            if not (_stamp(execution["created_at"]) <= _stamp(token["created_at"])
                    <= _stamp(doc["created_at"]) <= _stamp(token["consumed_at"]) <= _stamp(execution["ended_at"])):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if run_reads._registered_with(flow_id, doc["doc_id"], [token["token_id"]]):
            proven.append(token)
    if len(proven) != 1 or run_steps.written_by(doc["doc_id"]) != {"author": stages.AI, "provider_id": writer["provider_id"]}:
        _refuse("consumed_token_unverified")
    return {"writer_exec_id": execution["exec_id"], "writer_ai_run_id": origin,
            "token_id": proven[0]["token_id"], "doc_id": doc["doc_id"], "revision_no": 0}


def prepare_explicit_review(flow_id, attempt, doc_id, payload):
    """Attach the first missing result_review to the existing explicit loop request.

    Its normal fences/transaction own every mutation. A mismatch rolls everything
    back; the new execution/assignment later use the usual verdict/completion path.
    """
    run_steps.require_guard(flow_id)
    aid = attempt["attempt_id"]
    if stages.is_legacy_attempt(aid) or stages.current_review_assignment(aid, stages.RESULT_REVIEW) is not None:
        return None
    row = run_reads.node_run(attempt["run_id"], attempt["node_key"])
    writer = stages.store.read(aid, stages.RESULT, 0)
    if not row or row.get("result_doc_id") != doc_id or not writer or writer.get("actor") != stages.AI:
        return None
    if not graph_execution_hooks.explicit():
        _refuse("explicit_review_required")
    run, doc = run_steps.run_by_id(attempt["run_id"]), run_steps.document_row(doc_id)
    node = run_steps.run_node_row(flow_id, run, attempt["node_key"]) if run else None
    if not run or not doc or not node or run.get("status") not in ("idle", "running"):
        _refuse("context_unverified")
    proof = verify(flow_id, run, row, attempt, writer, doc, node)
    a = stages.start_stage(flow_id, run, node, aid, stages.RESULT_REVIEW, 1, author=stages.AI,
                           author_provider_id=writer["provider_id"], basis=stages.mark(doc),
                           explicit_retry=True, rerequest_of_seq=0)
    if not isinstance(a, dict) or a.get("actor") != stages.AI or not a.get("provider_id"):
        _refuse("real_reviewer_required")
    from flowgate.flow.card.settings.review.assigned import review_loop_request
    requested, resolved = payload.get("loop") or {}, review_loop_request(flow_id, a)
    if any(requested.get(k) != resolved.get(k) for k in ("reviewer_provider_id", "review_count", "rework_provider_id")):
        _refuse("review_settings_mismatch")
    stages.move(writer, stages.DONE)
    payload.update(assignment_ref=stages.ref_of(a), recovery_provenance=proof,
                   invocation_origin=stages.origin(a, stages.RESULT_REVIEW_ROUND, flow_id, doc=doc, round_no=1))
    return a
