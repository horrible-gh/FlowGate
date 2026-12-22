"""Exceptions of the workflow pipeline service: refused transitions, permissions and slot conflicts."""
from __future__ import annotations


class TransitionError(Exception):
    """Attempted an invalid transition."""


class WorkflowSlotConflictError(Exception):
    """A workflow slot already holds a different document.

    Carries the three identifiers an operator needs to trace a refused eviction — which
    slot, what was in it, and what tried to take it — and exposes them in the same
    ``{"error": {"code": ...}}`` shape as
    :class:`flowgate.workspace.document.core.mutation_policy.MutationPolicyError`, so an API
    layer can answer 409 without parsing an English sentence back apart.
    """

    code = "workflow_slot_occupied"

    def __init__(
        self,
        *,
        item_id: int,
        existing_doc_id: str | None,
        requested_doc_id: str,
    ):
        message = (
            f"Workflow slot item_id={item_id} is already held by {existing_doc_id}; "
            f"refusing to overwrite it with {requested_doc_id}."
        )
        super().__init__(message)
        self.item_id = item_id
        self.existing_doc_id = existing_doc_id
        self.requested_doc_id = requested_doc_id
        self.error = {
            "code": self.code,
            "message": message,
            "item_id": item_id,
            "existing_doc_id": existing_doc_id,
            "requested_doc_id": requested_doc_id,
        }

    def body(self) -> dict:
        return {"error": self.error}


class WorkflowDocumentAlreadyLinkedError(WorkflowSlotConflictError):
    """The document being registered already occupies a *different* slot.

    The sibling refusal to :class:`WorkflowSlotConflictError`, and the mirror image of it.
    That one defends the target slot: it holds someone else's document, so do not evict it.
    This one defends the document: it is already somebody's slot's result, so do not link
    it to a second slot. B0001 produced exactly this shape — 0454's ``0005-TR`` sitting in
    slots 4 and 6 at once — and migration 090's uq_wfseq_items_result_doc now refuses it at
    the database. Raised here so the refusal arrives as an identified workflow conflict
    rather than as a driver's IntegrityError, and so the check does not depend on which
    engine is underneath.

    Deliberately a *subclass*: every caller that already answers 409 to a refused slot
    write answers 409 to this one without being taught about it, while ``code`` keeps the
    two distinguishable for anyone who looks. The occupancy conflict keeps its own meaning
    — it is still raised, unchanged, whenever the target slot holds another document.

    ``existing_item_id`` names the slot that already holds the document; ``item_id`` is the
    slot the caller was trying to write. ``existing_doc_id`` is None because the target
    slot's occupant is not what is wrong here.
    """

    code = "workflow_document_already_linked"

    def __init__(
        self,
        *,
        item_id: int,
        existing_item_id: int | None,
        requested_doc_id: str,
    ):
        message = (
            f"Document {requested_doc_id} already occupies workflow slot "
            f"item_id={existing_item_id}; refusing to link it to item_id={item_id} as well."
        )
        Exception.__init__(self, message)
        self.item_id = item_id
        self.existing_item_id = existing_item_id
        self.existing_doc_id = None
        self.requested_doc_id = requested_doc_id
        self.error = {
            "code": self.code,
            "message": message,
            "item_id": item_id,
            "existing_item_id": existing_item_id,
            "requested_doc_id": requested_doc_id,
        }


class PermissionError(Exception):
    """Insufficient permissions."""
