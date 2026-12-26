"""AI invoke rows: what a run's worker registers, a paused chain, a group lease and a decided workflow.

Run rows themselves come from real runs (``POST /ai-invoke/start`` with the ``provider_process``
fake); these builders cover the rows a test cannot reach through a run of its own.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def register_result(flow: dict, owner: dict, run: dict, *, type_code: str = "N") -> dict:
    """The document a worker registers for ``run``: an open document past the run's baseline.

    Pass it as a ``provider_process`` step's ``work`` (``work=lambda run: register_result(...)``).
    """
    from testkit.seed import documents

    return documents.create_document(flow, owner, type_code=type_code, status="open",
                                     origin_ai_run_id=run["run_id"])


def revise_document(document: dict) -> dict:
    """``document`` revised once more (``revision_no`` + 1), as an edit run's worker revises it."""
    from flowgate.workspace.document.repository import documents

    current = documents.get_by_id(document["doc_id"])
    documents.update(document["doc_id"], {"revision_no": int(current.get("revision_no") or 0) + 1})
    return documents.get_by_id(document["doc_id"])


def decide_sequence(document: dict, steps: int = 2) -> list[dict]:
    """Decide ``document``'s workflow as ``steps`` design (D) steps and return its sequence items.

    A continuous run of ``document`` walks these steps; item ``n`` is labelled ``Design n``.
    """
    from flowgate.flow.workflow.decision import service as decision
    from flowgate.flow.workflow.repository import workflow_sequences

    decision.decide_workflow(document["doc_id"], "R", [
        {"id": number, "type": "D", "label": f"Design {number}"} for number in range(1, steps + 1)])
    sequence = workflow_sequences.get_sequence_by_doc_id(document["doc_id"])
    return workflow_sequences.get_sequence_items(sequence["id"])


def complete_step(flow: dict, owner: dict, document: dict, item_seq: int, *, approved: bool = True) -> dict:
    """Step ``item_seq`` of ``document``'s sequence gets its result: a D document registered in its slot.

    ``approved`` (the default) also approves that document, which is what makes the step complete.
    """
    from flowgate.flow.workflow.pipeline import service as pipeline
    from flowgate.flow.workflow.repository import workflow_sequences
    from flowgate.infra.db.connection import now_iso
    from flowgate.workspace.document.repository import documents as document_rows
    from testkit.seed import documents

    sequence = workflow_sequences.get_sequence_by_doc_id(document["doc_id"])
    item = next(row for row in workflow_sequences.get_sequence_items(sequence["id"])
                if row["item_seq"] == item_seq)
    result = documents.create_document(flow, owner, type_code="D", status="open")
    pipeline.register_workflow_result(
        item_id=item["id"], registered_path=f"docs/{result['doc_id']}.md",
        registered_doc_id=result["doc_id"], registered_at=now_iso(), actor_user_id=owner["user_id"])
    if approved:
        document_rows.update(result["doc_id"], {"doc_review_status": "approved"})
    return document_rows.get_by_id(result["doc_id"])


def finished_review_loop(run: dict) -> dict:
    """The document review loop of the finished ``run`` (a run detail), stopped on a passed review.

    This is the durable monitor card ``GET /ai-invoke/active-all`` rebuilds for the run's starter.
    """
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
    from flowgate.infra.db.connection import now_iso

    stamp = now_iso()
    row = loops.insert({
        "run_id": run["run_id"], "group_id": run["group_id"], "doc_ref": run["doc_ref"],
        "review_count": 1, "reviewer_provider_id": run["provider_id"],
        "review_criteria": "document_type_default", "rework_provider_id": run["provider_id"],
        "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0, "total_timeout_sec": 3600,
        "review_baseline_id": 0, "baseline_revision_no": 0, "starts_with_rework": False,
        "started_at": stamp, "deadline_at": stamp, "current_stage": "review"})
    stopped, latest = loops.checkpoint(
        run["run_id"], expected_round_no=row["round_no"], expected_stage="review",
        expected_updated_at=row["updated_at"], current_stage="stopped", stop_reason="review_passed")
    if not stopped:
        raise AssertionError(f"review loop of {run['run_id']} was not stopped")
    return latest


def finished_run(document: dict, started_by: dict, **fields) -> dict:
    """The stored record of a finished run ``started_by`` started on ``document``; ``fields`` override columns."""
    from flowgate.ai.invoke.repository import ai_invoke_runs
    from flowgate.infra.db.connection import now_iso

    stamp = now_iso()
    run_id = f"run-done-{next(_numbers)}"
    ai_invoke_runs.upsert({
        "run_id": run_id, "group_id": document["group_id"], "project_id": document["project_id"],
        "doc_ref": document["doc_id"], "mode": "single", "outcome": "complete", "issued_to": started_by["user_id"],
        "started_at": stamp, "finished_at": stamp, "created_at": stamp, "updated_at": stamp, **fields})
    return ai_invoke_runs.get(run_id)


def pause_chain(document: dict, paused_by: dict, *, target_seq: int = 1) -> dict:
    """A user pause row for ``document``'s Flow, as ``POST /ai-invoke/{run_id}/pause`` stores it."""
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains
    from flowgate.infra.db.connection import now_iso

    ai_invoke_paused_chains.upsert(
        group_id=document["group_id"], doc_ref=document["doc_id"], paused_by=paused_by["user_id"],
        paused_at=now_iso(), continuation_target_seq=target_seq, docs_target=1, docs_reached=0,
        stop_kind="user", stop_run_id=f"run-paused-{next(_numbers)}")
    return ai_invoke_paused_chains.get_by_group(document["group_id"])


def hold_lease(flow: dict, holder: dict, *, run_id: str | None = None, action_scope: str = "edit") -> dict:
    """A group lease held by a run this process does not know (a lease left behind).

    Under pytest the lease store keeps its rows per test phase, so call this inside the test body,
    not in a fixture.
    """
    from flowgate.ai.invoke.repository import group_ai_leases

    row = group_ai_leases.acquire(
        group_id=flow["group_id"], project_id=flow["project_id"],
        run_id=run_id or f"run-left-{next(_numbers)}", chain_id=None,
        action_scope=action_scope, worker_identity=holder["user_id"])
    if not row:
        raise AssertionError(f"lease not acquired for {flow['group_id']}")
    return row
