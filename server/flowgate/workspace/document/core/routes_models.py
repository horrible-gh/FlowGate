"""Request and response models of the documents router.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


# ── Request/response models ──────────────────────────────────────────────────────────

class DocumentCreate(BaseModel):
    doc_id: str
    project_id: str
    type_code: str
    seq: int
    title: str
    module: str = "none"
    group_id: Optional[str] = None
    sub_group_id: Optional[str] = None
    file_path: Optional[str] = None
    status: str = "draft"
    priority: Optional[str] = None
    due_date: Optional[str] = None
    direction: Optional[str] = None
    review_required: int = 0
    tv_type: Optional[str] = None
    pass_criteria: str = "all"
    worker_tier: Optional[str] = None
    target_id: Optional[str] = None
    triggered_by: Optional[str] = None
    meta: Optional[str] = None


class DocumentUpdate(BaseModel):
    title: Optional[str] = None
    file_path: Optional[str] = None
    priority: Optional[str] = None
    due_date: Optional[str] = None
    direction: Optional[str] = None
    review_required: Optional[int] = None
    meta: Optional[str] = None
    worker_tier: Optional[str] = None
    pass_criteria: Optional[str] = None


class DocumentContentUpdate(BaseModel):
    content: str


class DocumentUrlImportRequest(BaseModel):
    doc_id: str
    url: str


class RootTypeConvert(BaseModel):
    """Convert a workflow root document between R and B (NR0066.0003 §5)."""
    new_type: Literal["R", "B"]


class RegenerateRequest(BaseModel):
    """0064 T-B1d (P0006 §2.7): the method the body diagnosis showed. Without it the call is the old one."""
    expected_method: Optional[str] = None


class BodyRecoverySelection(BaseModel):
    doc_id: str
    expected_method: Optional[str] = None


class BodyRecoveryRequest(BaseModel):
    """0064 T-B1d (P0006 §2.8): the documents to recover, each with the method its diagnosis showed."""
    selections: list[BodyRecoverySelection]



class TransitionRequest(BaseModel):
    to_state: str = Field(..., description="State to transition to (draft/open/in_review/approved/rejected/cancelled/closed/archived)")
    reason: Optional[str] = None


class DocumentTypeCreate(BaseModel):
    project_id: str
    type_code: str
    type_name: str
    series: Literal["general", "instruction", "design", "work", "action"]
    sort_order: int = 0


class RelatedDocCreate(BaseModel):
    """Request to create a new related document (T180)."""
    project_id: str
    type_code: str
    title: str
    group_id: str
    target_id: str  # doc_id of the current document — relationship is set automatically
    template: str = "default"  # "default" | "none"
    module: str = "none"


class NextEmptyQuestionIn(BaseModel):
    """An AI-attached query for the next-empty document (group 0022 §5)."""
    reuse_rejection_reason: Optional[str] = None
    rejected_answer_id: Optional[int] = None
    options: list = []
    title: Optional[str] = None
    body: str


class NextEmptyDocumentCreate(BaseModel):
    """Request to create an empty document for the next workflow step."""
    project_id: str
    group_id: str
    prev_doc_id: str
    type_code: str
    title: str
    module: str = "none"
    # form ②: empty document + queries. Right after creation, in the
    # same transaction, attach them as asker_kind='ai' queries. None/ behaves the same as before.
    questions: Optional[list["NextEmptyQuestionIn"]] = None


class NextApprovedDocumentCreate(BaseModel):
    """Request to create an auto-approved instruction document for the next step.

    R0001 #2 / group 0048 P0005 §2-2: title/content are NOT accepted — the server
    generates them from the type label. type_code must be one of N | T | T2.
    """
    project_id: str
    group_id: str
    prev_doc_id: str
    type_code: str  # N | T | T2 only (gated in handler)
    module: str = "none"


class WorkflowUpdate(BaseModel):
    """Workflow finalization update request (T212)."""
    workflow_steps: Optional[list[str]] = None


class DocumentContentUpdateRpc(BaseModel):
    doc_id: str
    content: str


class WorkflowUpdateRpc(BaseModel):
    doc_id: str
    workflow_steps: Optional[list[str]] = None


class DocumentUpdateRpc(BaseModel):
    doc_id: str
    title: Optional[str] = None
    file_path: Optional[str] = None
    priority: Optional[str] = None
    due_date: Optional[str] = None
    direction: Optional[str] = None
    review_required: Optional[int] = None
    meta: Optional[str] = None
    worker_tier: Optional[str] = None
    pass_criteria: Optional[str] = None


class DocumentDeleteRpc(BaseModel):
    doc_id: str


class TransitionRequestRpc(BaseModel):
    doc_id: str
    to_state: str = Field(..., description="State to transition to")
    reason: Optional[str] = None


class MentionCopyRecordRpc(BaseModel):
    # record that the current user copied this document's
    # mention block (to hand it off to an AI worker). mention_kind is a stable code;
    # the client maps it to a localized badge label.
    doc_id: str
    mention_kind: str = Field(..., min_length=1, max_length=64)


# ── Final-approval (AC) workflow step — file-less ─────────────────────────────

class _GroupDocRef(BaseModel):
    doc_id: str


class _ReopenBody(BaseModel):
    doc_id: str
    target_seq: int


class _RestoreBody(BaseModel):
    doc_id: str
    destination_seq: Optional[int] = None
