"""Registering a document as the result of a workflow slot."""
from __future__ import annotations

import logging

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_item_results as db_wir
from flowgate.flow.workflow.pipeline.errors import WorkflowDocumentAlreadyLinkedError, WorkflowSlotConflictError
from flowgate.flow.workflow.pipeline.event_logger import EVT_WORKFLOW_SLOT_CONFLICT, log_event

# Records keep the logger name of the service module this code came from.
_log = logging.getLogger("flowgate.flow.workflow.pipeline.service")


# ── Workflow result registration ──────────────────────────────────────────────

def _log_workflow_slot_conflict(
    conflict: WorkflowSlotConflictError, *, actor_user_id: str
) -> None:
    """Record a refused slot write in workflow_events.

    Takes either refusal — the slot is held by another document
    (:class:`WorkflowSlotConflictError`) or the document already holds another slot
    (class:`WorkflowDocumentAlreadyLinkedError`). Both land under the same
    ``workflow_slot_conflict`` event type; ``metadata.code`` tells them apart, so an
    operator reconstructing an incident sees one stream of refused writes rather than two.

    Best-effort on purpose: the caller is about to receive the conflict itself, so a
    failure to write the audit row must not replace it with a different error.
    """
    try:
        doc = db_docs.get_by_id(conflict.requested_doc_id) or {}
        project_id = doc.get("project_id")
        if not project_id:
            return
        log_event(
            event_type=EVT_WORKFLOW_SLOT_CONFLICT,
            project_id=project_id,
            actor_user_id=actor_user_id,
            group_id=doc.get("group_id"),
            document_id=doc.get("id"),
            metadata=conflict.error,
        )
    except Exception as exc:  # pragma: no cover - audit must never mask the conflict
        _log.warning(
            "[workflow] slot conflict audit event failed (item_id=%s, requested=%s): %s",
            conflict.item_id, conflict.requested_doc_id, exc,
        )


def register_workflow_result(
    *,
    item_id: int,
    registered_path: str,
    registered_doc_id: str,
    registered_at: str,
    actor_user_id: str,
) -> dict | None:
    """Register a workflow result — claim the slot, then INSERT into workflow_item_results.

    Set workflow_sequence_items.result_doc_id when registering a result doc.

    the occupancy invariant. A slot is claimable only when it
    is empty or already holds ``registered_doc_id``; a slot holding a *different*
    document raises :exc:`WorkflowSlotConflictError` and keeps what it has. Re-registering
    the same document stays allowed, because that is what every rejected-resubmit
    revision does to its own slot.

    the other half of the same invariant, now enforced by
    uq_wfseq_items_result_doc (migration 090): one document, one slot. Linking a document
    that already occupies a different slot raises
    :exc:`WorkflowDocumentAlreadyLinkedError` even when the target slot is empty. Both
    refusals leave the data and the ledger exactly as they were.

    Two details of the order matter and are not incidental:

    * The claim is a conditional UPDATE (``db.workflow_sequences.claim_item_result_doc_id``),
      not a read followed by a write. Two callers racing for the same empty slot are
      resolved by the database, so exactly one wins and the loser writes nothing at all.
    * The claim runs **before** the ledger INSERT. The old order wrote
      ``workflow_item_results`` first, so a registration that had no business happening
      still left a row that reads like a successful one — that ledger is precisely what
      had to untangle to date the eviction. Now a refused attempt leaves no
      ledger row, and the refusal itself is what gets recorded (as a
      ``workflow_slot_conflict`` event).

    .. deprecated:: T601
        The doc_review_status transition logic was removed from this function.
        Callers must perform doc_review_status transitions directly.
        T602 is expected to remove this function itself.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq

    # the document may already be some other slot's result. Migration 090
    # makes that a unique-index violation, which would surface as the driver's
    # IntegrityError — engine-specific, and a 500 on paths that already know how to
    # answer 409. Ask the reverse lookup first and refuse in the vocabulary the callers
    # speak. Re-registering into the slot it is already in is not this case and stays
    # allowed: that is what every rejected-resubmit revision does.
    linked = _db_wfseq.get_item_by_result_doc_id(registered_doc_id)
    if linked is not None and linked.get("id") != item_id:
        already = WorkflowDocumentAlreadyLinkedError(
            item_id=item_id,
            existing_item_id=linked.get("id"),
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(already, actor_user_id=actor_user_id)
        raise already

    # `item is None` means the row does not exist — there is no occupant to defend and
    # the conditional UPDATE was a no-op, so this keeps the pre-0457 behaviour of
    # recording the result rather than inventing a conflict against a missing slot.
    #
    # The lookup above is a check, not a lock, so a claim can still lose the same race the
    # CAS below resolves — the constraint is what actually decides it. Re-read rather than
    # inspect the driver's error: if the document ended up in a slot that is not this one,
    # this call is the loser and gets the same refusal it would have got a moment earlier.
    try:
        item = _db_wfseq.claim_item_result_doc_id(item_id, registered_doc_id)
    except Exception as claim_exc:
        raced = _db_wfseq.get_item_by_result_doc_id(registered_doc_id)
        if raced is None or raced.get("id") == item_id:
            raise
        already = WorkflowDocumentAlreadyLinkedError(
            item_id=item_id,
            existing_item_id=raced.get("id"),
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(already, actor_user_id=actor_user_id)
        raise already from claim_exc
    occupant = (item or {}).get("result_doc_id")
    if item is not None and occupant != registered_doc_id:
        conflict = WorkflowSlotConflictError(
            item_id=item_id,
            existing_doc_id=occupant,
            requested_doc_id=registered_doc_id,
        )
        _log_workflow_slot_conflict(conflict, actor_user_id=actor_user_id)
        raise conflict

    db_wir.insert_result(
        item_id=item_id,
        registered_path=registered_path,
        registered_doc_id=registered_doc_id,
        registered_at=registered_at,
    )

    return db_docs.get_by_id(registered_doc_id)

