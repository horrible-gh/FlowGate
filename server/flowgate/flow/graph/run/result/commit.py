"""freeze and commit one attempt result; integration is the earlier implementation's caller.

The Stop gate covers Git and the following DB transaction, but no Flow guard or
DB transaction spans Git. A durable pending reservation closes the concurrent
execution-request window; W and commit trailers cover Git/restart idempotency.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.document.repository import documents
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.graph.store import run_store
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.gate.merge import commit as git_commit
from flowgate.flow.graph.run.execution import fencing, workspace
from flowgate.delivery.report.reflection import record as reflection

_a = tables.graph_node_attempts.c
_e = tables.graph_attempt_runs.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _ready(attempt_id, doc_id):
    fencing.check(attempt_id, "attempt_result_commit", statuses=fencing.OPENING)
    row = workspace.attempt(attempt_id)
    if run_store._one(sa.select(_e.exec_id).where(
            _e.attempt_id == attempt_id, _e.status.in_(["requested", "running"]))):
        raise fencing.refuse(attempt_id, "attempt_result_commit", "execution_active")
    doc = documents.get_by_id(doc_id)
    binding = run_store.registered_document_attempt(row["group_id"], doc_id)
    if not doc or doc.get("group_id") != row["group_id"] or not binding or binding["attempt_id"] != attempt_id:
        raise fencing.refuse(attempt_id, "attempt_result_commit", "document_attempt_mismatch")
    return row, doc


def _stored(row):
    entry = tr_commit_ledger.by_attempt(row["attempt_id"])
    return {"attempt_id": row["attempt_id"], "node_key": row["node_key"],
            "result_commit": row["result_commit"], "committed": bool(entry and entry.get("commit_sha")),
            "commit_sha": (entry or {}).get("commit_sha"),
            "skipped_reason": (entry or {}).get("skip_reason"), "reused": True}


def commit_result(attempt_id: str, doc_id: str) -> dict:
    """Called after executions ended, outside all transactions/Flow guards.

    idle is allowed for the engine processing a person's approval; stopping and
    invalidated attempts are refused with the existing durable fence event.
    Failures retain the reservation and dirty tree for this same call to retry.
    """
    initial = workspace.attempt(attempt_id)
    if not initial:
        raise fencing.refuse(attempt_id, "attempt_result_commit", "attempt_not_found")
    flow_id = initial["group_id"]
    # Also drains already-authorized token mutations. own_ok supports auto-approval's
    # node_hold; the guard is never held while waiting on this gate or on W.
    with fencing.exclusive(flow_id, own_ok=True):
        row, doc = fencing.guarded(flow_id, lambda: _ready(attempt_id, doc_id))
        if row.get("result_commit"):
            return _stored(row)
        root = workspace.source_root(attempt_id, document_ok=True)
        if root is None:
            def document_only():
                _ready(attempt_id, doc_id)
                run_store._affected(
                    sa.update(tables.graph_node_attempts)
                    .where(_equals(_a.attempt_id, attempt_id), _a.status == "active")
                    .values(input_source="document_only"))
            fencing.guarded(flow_id, document_only)
            return {"attempt_id": attempt_id, "node_key": row["node_key"], "result_commit": None,
                    "committed": False, "skipped_reason": "document_only"}
        project_id = workspace._project(row)
        _directory, _root, branch = workspace.location(row, project_id)

        def reserve():
            current, _doc = _ready(attempt_id, doc_id)
            if current.get("integration_status") not in (None, "", "none", "pending"):
                raise fencing.refuse(attempt_id, "attempt_result_commit", "integration_in_progress")
            run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active")
                .values(integration_status="pending", integration_reason="result_commit"))
        fencing.guarded(flow_id, reserve)
        # a ref-layout attempt commits on its detached tree and moves its dedicated ref.
        ref = workspace.attempt_head(row, project_id)
        outcome = git_commit.create_attempt_commit(
            project_id, root, branch, row["input_commit"], attempt_id, doc_id,
            tr_commit_service.commit_subject(doc), **({"ref": ref} if ref else {}))
        if outcome.get("committed") and outcome.get("commit_sha"):
            # the card's work commit gets its reflection now; never blocks the commit.
            reflection.record_commit(group_id=flow_id, node_key=row["node_key"], commit_sha=outcome["commit_sha"],
                                     commit_kind="work", root=root, project_id=project_id,
                                     doc_id=doc_id, attempt_id=attempt_id)
        reason = outcome.get("skipped_reason")
        if not outcome.get("committed") and reason not in ("no_changes", "artifacts_only"):
            def failed():
                _ready(attempt_id, doc_id)
                run_store._affected(
                    sa.update(tables.graph_node_attempts).where(_equals(_a.attempt_id, attempt_id))
                    .values(integration_reason="result_commit:" + str(reason or "commit_failed")))
            fencing.guarded(flow_id, failed)
            return {**outcome, "attempt_id": attempt_id, "node_key": row["node_key"], "result_commit": None}
        result = outcome.get("commit_sha") if outcome.get("committed") else row["input_commit"]
        if not result:
            raise RuntimeError("attempt commit returned no verified result")

        def record():
            current, _doc = _ready(attempt_id, doc_id)
            if current.get("result_commit"):
                return _stored(current)
            ownership = {"group_id": flow_id, "doc_id": doc_id,
                         "attempt_id": attempt_id, "node_key": row["node_key"]}
            if outcome.get("committed"):
                tr_commit_ledger.record_commit(
                    **ownership, commit_sha=result, commit_subject=outcome["subject"])
            else:
                tr_commit_ledger.record_no_commit(**ownership, skip_reason=reason)
            # Same transaction as the ledger: a rollback leaves neither half.
            changed = run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active",
                       sa.func.coalesce(_a.result_commit, "") == "")
                .values(result_commit=result, integration_status="pending", integration_reason=None))
            if changed != 1:
                raise RuntimeError("attempt result changed while recording")
            return {**outcome, "attempt_id": attempt_id, "node_key": row["node_key"], "result_commit": result}
        return fencing.guarded(flow_id, record)
