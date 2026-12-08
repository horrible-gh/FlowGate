"""Document REST API router (aligned with D009 r3 / D017 r1).

Endpoints:
  POST   /documents                       Create document
  GET    /documents                       List documents
  GET    /documents/{doc_id}              Get single document
  PATCH  /documents/{doc_id}              Update document fields
  DELETE /documents/{doc_id}              Delete document
  POST   /documents/{doc_id}/transitions  State transition
  POST   /documents/related               Create related document (T180)

RBAC: assumes rbac.decorators.require_permission.
      When not implemented, stub as no-op decorator (noted in TR).
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json as _json
import logging as _logging
import re as _re
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from flowgate.infra import db
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.conversation.repository import conversation_turns as conv_turn_store
from flowgate.workspace.conversation.repository import mention_copies as db_mention_copies
from flowgate.workspace.document import attachments
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core import document_types
from flowgate.workspace.project.templates import service as template_service
from flowgate.workspace.document.core import url_import as url_import_service
from flowgate.workspace.document.core.roots import live as _live_root
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.flow.graph.http import v01_contact as _graph_contact  #
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    INSTRUCTION_AUTO_TYPES,
    WORK_PLAN_TYPE,
    is_server_assembled_type,
)
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns import turn as conversation_turn_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage.paths import get_storage_root

_log = _logging.getLogger(__name__)

# Auto-complete workflow step types: created already-approved (see create flow,
# M sets doc_review_status='approved'), have no review action, and are therefore
# never an actionable workflow head. They are notes, not gates — the time machine
# does not reset them, and head derivation never selects an existing one.
# CH (conversation/chat) joins M here per the earlier implementation.0008 /: a chat doc is a
# non-gate, auto-approved note whose body accumulates dialogue turns.
# Defined in documents.constants so review guards and creation paths share one source.
# Conversation (chat) types — auto-complete like M, plus two extra behaviours:
# owner-targeted SSE on edit and turn carry-over at the content
# cap (§7). Kept separate from AUTO_COMPLETE_TYPES so memo (M) behaviour is
# untouched by those conversation-only paths.
CONVERSATION_TYPE_CODES = {"CH"}
WORKFLOW_ROOT_TYPES = {"R", "B"}


def _reject_if_group_archived(doc: dict) -> None:
    from flowgate.workspace.project.repository import groups as db_groups

    if db_groups.is_archived(doc.get("group_id")):
        raise HTTPException(status_code=409, detail={
            "code": "flow_archived", "message": "Restore the archived Flow before making changes.",
        })


def _reject_if_group_disposed(doc: dict) -> None:
    """Reject a forward modification when the document's group has been disposed (409).

    TR0079.0003 rework (2nd pass). The inbox ingestion guard (rev3) made the AI-worker
    edit path inert for a discarded group, but a logged-in user editing through the web
    UI reaches the document-content / workflow / field-update / transition / conversation
    endpoints in THIS router, which only checked is_document_editable (status / final
    approval) and never the disposed-group signal. That is the exact rejected symptom —
    "documents in a discarded group can still be edited just fine" (test.test.0024.0001-R edits fine after the group's
    DC discard). Shares process_service.is_group_disposed with the inbox and workflow
    guards (single source of truth: the file-less DC marker), so it fails open for live
    groups and on any lookup failure — legitimate work on a live group is never blocked.
    """
    from flowgate.workspace.document.workflow import process as _process_service
    _reject_if_group_archived(doc)
    if _process_service.is_group_disposed(doc.get("group_id")):
        raise HTTPException(
            status_code=409,
            detail="Modification not allowed: the group has been disposed.",
        )


def _reject_if_group_ai_running(doc: dict) -> None:
    """Compatibility entry point backed by the authoritative DB mutation policy."""
    from flowgate.workspace.document.core.mutation_policy import (
        assert_group_mutation_allowed,
        human_principal,
    )

    assert_group_mutation_allowed(
        doc.get("group_id"), human_principal(), "document mutation"
    )


def _reject_if_revert_pending(doc: dict) -> None:
    """409 ``workflow_revert_pending`` while the group's Time Machine commit cancel is
    pending (0660 T0004 §3, RC3). Only ``/return-point/cancel-commits`` stays open."""
    from flowgate.flow.workflow.decision.rework import assert_no_revert_pending

    if doc.get("group_id"):
        assert_no_revert_pending(doc["group_id"])

def _get_project_branch(project_id: str) -> str:
    """Dynamically look up project_settings.branch. Falls back to 'main' on failure."""
    try:
        from flowgate.workspace.project.repository import projects as _proj

        settings = _proj.get_settings(project_id)
        if settings:
            return (settings.get("branch") or "main").strip() or "main"
    except Exception:
        pass
    return "main"


# Checks each call against the target's stored project (rbac.access.can).
from flowgate.account.identity.rbac.access import require_target_permission as require_permission

router = APIRouter(prefix="/documents", tags=["Documents"])

# Document types subject to parent transition on child creation (T528)
_PARENT_CLOSE_TYPE_CODES = {"R", "B", "M"}

# How many documents of a group are read at once for the head/root decision (0291 T3).
# Originally the literal 100 inside _parse_doc_workflow. It now also decides "was the list
# truncated" — if so the root is re-checked with a narrow query — so it is named and kept in one place.
_GROUP_DOC_SCAN_LIMIT = 100


def _try_close_parent_on_child_created(
    parent_doc_id: str,
    actor_user_id: str,
) -> None:
    """Automatically transition parent document (R/M) from open → closed on child creation (T528).

    On transition failure, only log and ignore (T518 pattern).
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.flow.workflow.pipeline.service import (
        transition_document as _pipeline_transition,
    )

    try:
        parent = _db_docs.get_by_id(parent_doc_id)
        if parent is None:
            return
        if parent.get("type_code") not in _PARENT_CLOSE_TYPE_CODES:
            return
        if parent.get("status") != "open":
            return
        _pipeline_transition(
            doc_id=parent_doc_id,
            action="child_created",
            actor_user_id=actor_user_id,
            user_permissions={"document.update", "document.approve"},
        )
    except Exception as _e:
        _log.warning(
            "open→closed (child_created) transition failed for parent %s: %s",
            parent_doc_id,
            _e,
            exc_info=True,
        )


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


class _BodyUnavailable(HTTPException):
    """Keep the old detail string while adding a top-level reason at content routes."""
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(status_code=404, detail={
            "file_path_missing": "Document file path is missing.",
            "file_not_found": "Document file not found.",
            "path_unresolved": "Not found",
        }[reason])

    def response(self) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": self.detail, "reason": self.reason})


def _document_file_path(doc: dict) -> Path:
    """Resolve a document's stored file_path to a jailed absolute Path.

    Delegates to the unified storage.paths.resolve_storage_path() (L0054.0002 §4).
    Kept as a thin wrapper so callers retain the HTTPException contract: a missing
    column → 404 "missing", an unresolvable/escaping path → 404 "Not found".
    """
    raw = (doc.get("file_path") or "").strip()
    if not raw:
        raise _BodyUnavailable("file_path_missing")

    project_id = doc.get("project_id")
    branch = (doc.get("branch") or "main") or "main"
    resolved, state = storage_paths.locate_storage_path(raw, project_id, branch=branch)
    if state == "path_unresolved":
        raise _BodyUnavailable(state)
    if resolved is None:
        # Use the same normalized candidate order as reads, including /storage/
        # legacy paths. A missing file remains writable only inside the jail.
        for candidate, inside in storage_paths.storage_path_candidates(raw, project_id, branch):
            if inside:
                return candidate
        raise _BodyUnavailable("path_unresolved")
    return resolved


def _short_doc_code(doc: dict) -> str:
    """Derive the short ``{seq}-{type}`` doc_code from a document's full doc_id.

    Mirrors inbox_routes._resolve_storage_path: strip the group_id prefix so the
    recomputed canonical filename matches the rest of the storage layout.
    """
    doc_id = doc.get("doc_id") or ""
    group_id = doc.get("group_id") or ""
    if group_id and (doc_id.startswith(group_id + ".") or doc_id.startswith(group_id + "-")):
        return doc_id[len(group_id) + 1:]
    return doc_id


def _regenerate_target_path(doc: dict) -> Path:
    """Resolve the path a regenerated file should be written to (R0001 / NR0003).

    Unlike :func:`_document_file_path`, this never raises and never requires the file
    to already exist — the whole point is that the file is *missing*. When ``file_path``
    is present it reconstructs the originally-intended absolute location (so recovery
    lands where the document expects it); when ``file_path`` is empty or escapes the
    storage jail it recomputes the canonical D013 §5 path from DB metadata.
    """
    raw = (doc.get("file_path") or "").strip()
    project_id = doc.get("project_id")
    branch = (doc.get("branch") or "main") or "main"
    if raw:
        resolved = storage_paths.resolve_storage_path(raw, project_id, branch=branch)
        if resolved is not None:
            return resolved  # file unexpectedly exists / branch-drift hit
        root = get_storage_root(project_id).resolve()
        cand = (
            Path(raw) if (Path(raw).is_absolute() or _re.match(r"^[A-Za-z]:", raw))
            else root / raw
        ).resolve(strict=False)
        if storage_paths._within_allowed_roots(cand, project_id):
            return cand
        # escaping path → fall through to a recomputed jailed path
    filename = "document.md"
    if str(doc.get("type_code") or "").upper() == WORK_PLAN_TYPE:
        # A work plan's canonical body is JSON (decision 2). Recomputing a `.md`
        # name here would recover the document into a file its own reader cannot open.
        from flowgate.flow.workplan.plan import service as _wp

        filename = _wp.DOCUMENT_FILENAME
    return storage_paths.document_path(
        project_id=project_id,
        group_code=doc.get("group_id") or "",
        doc_code=_short_doc_code(doc),
        filename=filename,
        module=doc.get("module") or "none",
        branch=branch,
    )


def _latest_revision_body(doc_id: str, project_id: Optional[str]) -> Optional[str]:
    """Return the body of the newest readable revision backup, or None (NR0003 §3a).

    On every inbox edit the prior file is copied to ``revisions/{doc_id}.r{n}.md`` and
    recorded in ``document_revisions``. When the live file is lost we can restore the
    last-saved body from the newest backup that still resolves to a real file. Returns
    None when there is no backup (e.g. revision_no=0 / pruned by delete_old).
    A backup that cannot be read or is not UTF-8 is skipped for the next older one
    (0064 T-B1d: one broken backup never stops the body diagnosis).
    """
    from flowgate.workspace.document.repository import document_revisions as _db_rev
    try:
        revisions = _db_rev.list_by_doc(doc_id)  # newest first (revision_no DESC)
    except Exception:
        return None
    for row in revisions:
        backup_path = (row.get("backup_path") or "").strip()
        if not backup_path:
            continue
        resolved = storage_paths.resolve_storage_path(backup_path, project_id)
        if resolved is not None and resolved.is_file():
            try:
                return resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
    return None


def _broadcast_document_refresh(doc: dict) -> None:
    """Best-effort SSE so an open MdViewer reloads after regeneration (NR0003 §4).

    Mirrors the append_conversation_turn broadcast; failures are swallowed so a
    successful regeneration is never undone by an SSE hiccup.
    """
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.DOCUMENT_EXPLORER_REFRESH,
            payload={
                "operation": "updated",
                "doc_id": doc.get("doc_id"),
                "type": doc.get("type_code"),
                "title": doc.get("title"),
                "status": doc.get("status"),
            },
            audience="*",
            project=doc.get("project_id"),
            group_id=doc.get("group_id"),
            doc_id=doc.get("doc_id"),
        ))
    except Exception as _sse_exc:  # pragma: no cover - defensive
        _log.warning("[regenerate] SSE publish failed (ignored): %s", _sse_exc)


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


# ── Internal helpers ─────────────────────────────────────────────────────────────────

def _parse_doc_workflow(doc: dict) -> dict:
    """Parse the workflow_steps JSON string from a documents row into a list.

    For non-root documents, find the R/B workflow root in the same group and
    attach its workflow metadata for sequence/action-bar display.
    """
    raw = doc.get("workflow_steps")
    parsed: Optional[list] = None
    if isinstance(raw, str):
        try:
            parsed = _json.loads(raw)
        except Exception:
            parsed = None
    elif isinstance(raw, list):
        parsed = raw

    out: dict = {
        **doc,
        "workflow_steps": parsed,
    }
    if doc.get("type_code") in WORKFLOW_ROOT_TYPES:
        out["workflow_root_type"] = doc.get("type_code")

    # rejection_history: DB TEXT → list
    raw_history = doc.get("rejection_history")
    if isinstance(raw_history, str):
        try:
            parsed_history = _json.loads(raw_history)
            if not isinstance(parsed_history, list):
                parsed_history = []
        except (ValueError, TypeError):
            parsed_history = []
    elif isinstance(raw_history, list):
        parsed_history = raw_history
    else:
        parsed_history = []
    # attach the same AI provider evidence api/v1/document_routes
    # attaches (rejection_provider/response_provider), via the one shared function, so
    # the console UI and the T-API worker view of the same rejection cannot disagree.
    from flowgate.flow.workflow.pipeline.service import enrich_rejection_history_provenance
    from flowgate.workspace.document.repository import document_reviews as _db_reviews_actor
    # (T-1): each item also tells its actors (the AI, the issuer as requested_by only).
    out["rejection_history"] = [_db_reviews_actor.rejection_actors(item)
                                for item in enrich_rejection_history_provenance(parsed_history)]

    # read the group's document list **once, first**, and let the R/B root lookup and
    # the head decision below share that result. Previously the root was fetched by two narrow
    # queries (R, then B) and then the same group's whole document list was read again — even
    # though the latter fully contains the former. Up to 3 → 1 per document response.
    #
    # ``list_documents`` sorts identically for both calls (``ORDER BY updated_at DESC``), so
    # picking the first R (or first B) from the list yields the same row as ``type_code=R,
    # limit=1`` — **only when the list was not truncated.** Past 100 documents in a group the
    # root may lie outside those 100, and it falls back to the old narrow query.
    group_head = None
    candidates: list = []  # all group docs; also used for 'pending' derivation below
    if doc.get("project_id") and doc.get("group_id"):
        from flowgate.workspace.document.repository import documents as _db_docs_chain
        try:
            candidates = _db_docs_chain.list_documents(
                project_id=doc["project_id"],
                group_id=doc["group_id"],
                limit=_GROUP_DOC_SCAN_LIMIT,   # group sizes are tiny; we filter in Python below
            )
        except Exception:
            candidates = []
    _candidates_truncated = len(candidates) >= _GROUP_DOC_SCAN_LIMIT

    if doc.get("type_code") not in WORKFLOW_ROOT_TYPES and doc.get("group_id") and doc.get("project_id"):
        from flowgate.workspace.document.repository import documents as _db_docs
        try:
            # only a live root (R/B, not cancelled, not succeeded) is the parent.
            live = _live_root.live_roots(candidates)
            roots = [c for c in live if c.get("type_code") == "R"][:1]
            if not roots:
                roots = [c for c in live if c.get("type_code") == "B"][:1]
            if not roots and (_candidates_truncated or not candidates):
                # The list was truncated or unreadable — absence cannot be concluded, so check.
                roots = _db_docs.list_live_roots(
                    doc["project_id"], doc["group_id"], "R", limit=1,
                ) or _db_docs.list_live_roots(
                    doc["project_id"], doc["group_id"], "B", limit=1,
                )
            if roots:
                parent_root = roots[0]
                root_doc_id = parent_root.get("doc_id")
                out["parent_root_doc_id"] = root_doc_id
                out["workflow_root_type"] = parent_root.get("type_code")
                # Kept for older clients until the response contract is fully renamed.
                out["parent_r_doc_id"] = root_doc_id
                if not parsed:
                    parent_raw = parent_root.get("workflow_steps")
                    if isinstance(parent_raw, str):
                        try:
                            out["workflow_steps"] = _json.loads(parent_raw)
                        except Exception:
                            pass
                    elif isinstance(parent_raw, list):
                        out["workflow_steps"] = parent_raw
        except Exception:
            pass

    # Resolve group head by direct documents-table lookup (PM 4-step spec, T818).
    # NOT using workflow_sequence_items.result_doc_id (rejected by PM thrice).
    # the document list was already read above (``candidates``); this only filters it.
    #
    # The two constants are defined here, not inside the try. They used to sit in the lookup
    # block, so if the lookup raised, the head decision below blew up with NameError — a worse
    # failure than not reading the list. They are independent of the list and must always exist.
    NON_HEAD_TYPES = WORKFLOW_ROOT_TYPES | {"Q"} | AUTO_COMPLETE_TYPES
    APPROVED_STATUSES = {"approved", "wf_done"}
    # Filter: workflow-step docs only, not yet approved.
    # Auto-complete types (memos) are never an actionable head — invariant
    # guard so an existing memo can never surface as the head regardless of
    # its stored status (B / defence-in-depth alongside the reopen guard).
    in_progress = [
        c for c in candidates
        if c.get("type_code") not in NON_HEAD_TYPES
        and c.get("status") != "archived"
        and (c.get("doc_review_status") is None
             or c.get("doc_review_status") not in APPROVED_STATUSES)
    ]
    # Pick the earliest-seq in-progress doc (the next step in workflow order).
    in_progress.sort(key=lambda c: (c.get("seq") or 0))
    group_head = in_progress[0] if in_progress else None

    final_approved = (
        doc.get("doc_review_status") == "wf_done"
        or any(
            _live_root.is_live_root(c)                      # 
            and c.get("doc_review_status") == "wf_done"
            for c in candidates
        )
    )
    out["is_final_approved"] = final_approved
    # (rework): a disposed group is recorded by a file-less DC document
    # (process_service.dispose_group) — the requirement stays wf_in_progress and the
    # group status is untouched, so the DC document is the only reliable discard marker
    # (same signal the dashboard exclusion uses). Surface it so the client can collapse
    # the review/workflow action bar for every document in a discarded group.
    out["group_disposed"] = any(
        c.get("type_code") == "DC" for c in candidates
    )
    out["is_editable"] = document_service.is_document_editable(
        doc,
        final_approved=final_approved,
    )

    # D030 §3.5: single-shot sequence lookup — reused for 'pending' derivation below
    # and workflow_steps / next_step_exists population (T818; no sequence-walk).
    root_doc_id_for_head = (
        doc["doc_id"]
        if doc.get("type_code") in WORKFLOW_ROOT_TYPES
        else out.get("parent_root_doc_id") or out.get("parent_r_doc_id")
    )
    if _live_root.is_succeeded_root(doc):
        # a succeeded root reads the head of the live root at its chain's end.
        root_doc_id_for_head = _live_root.live_end_doc_id(
            doc, {c["doc_id"]: c for c in candidates if c.get("doc_id")} if not _candidates_truncated else None,
        ) or doc["doc_id"]
    seq_items: list = []
    _seq_found = False
    if root_doc_id_for_head:
        from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
        try:
            _seq = _db_wfseq.get_sequence_by_doc_id(root_doc_id_for_head)
            if _seq:
                seq_items = _db_wfseq.get_sequence_items(_seq["id"]) or []
                _seq_found = True
        except Exception:
            pass

    def _effective_head_from_seq_items(items: list[dict]) -> dict | None:
        review_by_doc_id = {
            c.get("doc_id"): c.get("doc_review_status")
            for c in candidates
            if c.get("doc_id")
        }

        # (the earlier change): a *pending* (not-yet-created) auto-approve slot (M / CH)
        # IS an actionable "create next document" step — it just auto-approves on
        # creation. Excluding it from `pending` made the resolver return None when the
        # only remaining slot was a memo/chat, which collapsed the head to the synthetic
        # AC gate (action bar showed [final approval] instead of [create document]).
        # The canonical SSOT (workflow_sequences.get_effective_head) does NOT type-filter
        # the `result_doc_id IS NULL` branch, so the action-bar head diverged from the
        # head that create_next_empty / worker inbox actually advance to. Align them:
        # keep excluding REALIZED auto-approve docs (T818 invariant — an existing memo
        # never re-surfaces as head) but allow PENDING M / CH as head candidates.
        pending_non_head = NON_HEAD_TYPES - AUTO_COMPLETE_TYPES  # roots + Q only
        linked: list[tuple[dict, int]] = []
        pending: list[tuple[dict, int]] = []
        for index, item in enumerate(items):
            item_type = item.get("type")
            result_doc_id = item.get("result_doc_id")
            if result_doc_id:
                result_review = item.get("result_doc_review_status")
                if result_review is None:
                    result_review = review_by_doc_id.get(result_doc_id)
                if item_type not in NON_HEAD_TYPES and result_review not in APPROVED_STATUSES:
                    linked.append((item, index))
            elif item_type not in pending_non_head:
                pending.append((item, index))

        sort_key = lambda pair: (pair[0].get("sort_order", pair[1]), pair[1])
        if linked:
            linked.sort(key=sort_key)
            return linked[0][0]
        if pending:
            pending.sort(key=sort_key)
            return pending[0][0]
        return None

    # Premature-AC guard: an already-opened AC (final-approval) document lingers
    # as an in_progress group doc after new pending steps are inserted before it
    # (sequence edit). It must NOT win head resolution while earlier actionable
    # slots are still unrealized — otherwise head_index lands at len(steps) and the
    # strip paints those empty steps 'done'. When the sequence still has an
    # unrealized non-AC slot, defer to the sequence head (resolved in the branch
    # below). The legitimate "all steps realized → AC head" case is preserved:
    # get_effective_head returns None there, so group_head stays the AC doc.
    if (
        group_head is not None
        and group_head.get("type_code") == "AC"
        and _seq_found
    ):
        _eff = _effective_head_from_seq_items(seq_items)
        if _eff and _eff.get("type") not in (None, "AC"):
            group_head = None

    if group_head is not None:
        out["workflow_head_doc_id"]            = group_head["doc_id"]
        out["workflow_head_doc_number"]        = group_head["doc_id"]
        out["workflow_head_doc_title"]         = group_head.get("title")
        out["workflow_head_doc_review_status"] = group_head.get("doc_review_status")
        out["workflow_head_type"]              = group_head.get("type_code")
        out["workflow_head_status"]            = "in_progress"
    elif doc.get("project_id") and doc.get("group_id"):
        # 'pending' if sequence has unrealized steps, 'done' if complete.
        # Applies to all doc types (NR158: removes T829's R-only restriction).
        if seq_items:
            # Next pending step from the sequence SLOTS (each has its own identity
            # + result_doc_id), via the same SSOT as create's get_effective_head.
            # NOT by matching document TYPE — type matching collapses repeated types
            # (e.g. M appearing twice) to one and skips the later occurrence, which
            # made the head disagree with create_next_empty for such workflows.
            eff_head = _effective_head_from_seq_items(seq_items)
            head_type = eff_head.get("type") if eff_head else None
            if head_type is not None:
                out["workflow_head_status"] = "pending"
                out["workflow_head_type"] = head_type
            else:
                # All actionable steps realized. The final approval (AC) is an
                # explicit step, not a document: keep the head at AC/pending until
                # the R doc is finalized (wf_done), then the workflow is done.
                root_done = any(
                    _live_root.is_live_root(c)              # 
                    and c.get("doc_review_status") == "wf_done"
                    for c in candidates
                )
                # Mandatory final-approval (AC) gate (M042 / the earlier change): every workflow ends
                # in an explicit final approval, even memo / auto-approved instruction chains.
                # When all document steps are realized + approved but final approval has NOT
                # happened yet, keep the head at AC/pending so the action bar surfaces the
                # [final approval] control. Only report 'done' once final approval is actually
                # performed — the root is finalized (wf_done) or an approved AC document exists.
                # (b39f6b8 had collapsed this to always-'done', auto-finalizing the workflow
                #  and removing the final-approval action — the regression in the earlier change.)
                ac_done = any(
                    c.get("type_code") == "AC"
                    and c.get("status") != "archived"
                    and c.get("doc_review_status") in APPROVED_STATUSES
                    for c in candidates
                )
                if root_done or ac_done:
                    out["workflow_head_status"] = "done"
                else:
                    out["workflow_head_type"] = "AC"
                    out["workflow_head_status"] = "pending"
        else:
            # seq_items is empty. Two very different situations collapse here — keep
            # them apart:
            #  • _seq_found True  → the sequence ROW exists but every item was deleted
            #    (a decided workflow emptied of all steps — the the regression "decided but empty" zombie).
            #    This is NOT a finished workflow: the only legitimate terminal state is the
            #    AC (final-approval) gate (M042 / the earlier change). Reporting 'done' here made the
            #    strip paint [done] and let the group chain advance past a broken/empty
            #    workflow. Report a distinct 'empty' status so the client routes to recovery
            #    ([edit sequence]) instead of [done]/auto-advance.
            #  • _seq_found False → no sequence at all (undecided root, or a non-workflow
            #    doc with no R parent). Preserve the pre-existing terminal 'done' fallback
            #    (NR158 — test_n158_non_r_no_seq_items_fallback_done).
            out["workflow_head_status"] = "empty" if _seq_found else "done"

    # Populate workflow_steps and next_step_exists from the already-fetched seq_items.
    if _seq_found:
        if not out.get("workflow_steps") and seq_items:
            steps = [item.get("type") for item in seq_items if item.get("type")]
            if steps:
                out["workflow_steps"] = steps
        # Resolve the head's POSITION in the sequence (workflow_head_index) by
        # slot IDENTITY, so the strip can colour the correct cell when a type
        # repeats (e.g. M twice). Matching by type alone hits the first M and
        # mis-colours the strip.
        eff_head_type = out.get("workflow_head_type")
        head_doc_id = out.get("workflow_head_doc_id")
        head_idx = None
        if head_doc_id:
            # in-progress existing doc → the slot it is registered to
            for i, item in enumerate(seq_items):
                if item.get("result_doc_id") == head_doc_id:
                    head_idx = i
                    break
        if head_idx is None and eff_head_type:
            # pending step → first not-yet-realized slot of this type
            for i, item in enumerate(seq_items):
                if item.get("type") == eff_head_type and not item.get("result_doc_id"):
                    head_idx = i
                    break
        if eff_head_type == "AC" and head_idx is None:
            head_idx = len([it for it in seq_items if it.get("type")])
        out["workflow_head_index"] = head_idx
        # Resolve the VIEWED doc's own slot index (workflow_self_index) by slot
        # identity, so the DocInfoPanel "next" box can find the step that follows
        # THIS doc even when its type repeats (e.g. M at slots 1 and 4). A client
        # type-based indexOf collapses repeats to the first slot. None when the
        # viewed doc is not a realized step slot (R / AC / not yet registered).
        self_idx = None
        _self_doc_id = doc.get("doc_id")
        for i, item in enumerate(seq_items):
            if item.get("result_doc_id") == _self_doc_id:
                self_idx = i
                break
        out["workflow_self_index"] = self_idx
        # next_step_exists = there IS a head step to advance to — NOT "a step after the
        # head". A present head_idx already means an advanceable step (the next doc to
        # create/approve, or the synthetic AC final-approval head whose head_idx is
        # len(steps)). b39f6b8 changed this to `head_idx < step_count - 1`, which goes
        # False whenever the head is the LAST sequence slot — i.e. the last real doc
        # before the (synthetic, off-sequence) AC gate. Concretely, group test.test.0007
        # has steps [N,NR,T,TR] with TR pending (head_idx=3, step_count=4): 3 < 3 is
        # False, so the action bar blanked on every approved doc whose next step is TR
        # (next-next = final approval). This is the the earlier change regression the prior fix
        # missed — restored to the pre-b39f6b8 semantics.
        if eff_head_type == "AC":
            out["next_step_exists"] = True
        else:
            out["next_step_exists"] = head_idx is not None

    return out


# ── Document endpoints ──────────────────────────────────────────────────────────

@router.post("", status_code=201)
@require_permission("project.document.create")
def create_document(
    body: DocumentCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create a document."""
    import logging as _logging
    data = body.model_dump()
    if str(data.get("type_code") or "").upper() == WORK_PLAN_TYPE:
        raise HTTPException(status_code=410, detail={"code": "work_plan_retired"})
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_type(data.get("type_code")):
        # F99-5: a new T2 instruction (or TR2 proposal) would open a TR2 apply proposal.
        raise retirement.http_exception("document_create")
    _reject_if_group_archived(data)
    _reject_if_group_ai_running(data)
    if str(data.get("type_code") or "").upper() == "TR2":
        raise HTTPException(
            status_code=409,
            detail="Create TR2 through the canonical proposal submission.",
        )
    if not data.get("owner_id"):
        data["owner_id"] = current_user["user_id"]

    # Auto-create a .md file when no file_path is given but group_id is available
    if not data.get("file_path") and data.get("group_id"):
        doc_code = f"{data['type_code']}{data['seq']:03d}"
        slug = _slugify_title(data["title"])
        doc_file_path = storage_paths.document_path(
            project_id=data["project_id"],
            group_code=data["group_id"],
            doc_code=doc_code,
            filename=f"{slug}.md",
            subgroup_code=data.get("sub_group_id") or None,
            module=data.get("module", "none"),
            branch=_get_project_branch(data["project_id"]),
        )
        md_content = (
            f"---\n"
            f"title: {data['title']}\n"
            f"type: {data['type_code']}\n"
            f"doc_id: {data['doc_id']}\n"
            f"---\n\n"
        )
        try:
            doc_file_path.parent.mkdir(parents=True, exist_ok=True)
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
            data["file_path"] = storage_paths.to_storage_relative(
                doc_file_path, data["project_id"]
            )
        except Exception:
            _logging.getLogger(__name__).warning(
                "Failed to create document file: %s", doc_file_path, exc_info=True
            )

    doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
    # T823: transition non-root docs to pending_review immediately.
    if data.get("type_code", "").upper() not in WORKFLOW_ROOT_TYPES:
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        transition_document_review(
            doc_id=data["doc_id"],
            action="submit",
            actor_user_id=current_user["user_id"],
            user_permissions={"document.update"},
        )
        from flowgate.workspace.document.repository import documents as _db_docs
        refreshed = _db_docs.get_by_id(data["doc_id"])
        if refreshed is not None:
            doc = refreshed
    return doc


# ── Create related document (T180) ─────────────────────────────────────────────────

_RELATED_ALLOWED_TYPES = {"DS", "N", "T", "TS", "M", "Q"}


def _slugify_title(text: str) -> str:
    text = text.strip().lower()
    text = _re.sub(r"[\s\-]+", "_", text)
    text = _re.sub(r"[^a-z0-9_]", "", text)
    text = _re.sub(r"_+", "_", text).strip("_")
    return text[:50] or "untitled"


def _short_group_code(group_id: str) -> str:
    return group_id.rsplit(".", 1)[-1] if group_id else ""


def _next_workflow_type(sequence_id: int, current_item_id: int) -> str:
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq

    items = _db_wfseq.get_sequence_items(sequence_id)
    for idx, item in enumerate(items):
        if item.get("id") == current_item_id and idx + 1 < len(items):
            return str(items[idx + 1].get("type") or "")
    return ""


def _build_next_empty_content(
    *,
    project_id: str,
    module: str,
    group_id: str,
    type_code: str,
    doc_code: str,
    title: str,
    target_id: str,
    next_type: str,
) -> str:
    lines = [
        "---",
        f"project: {project_id}",
        f"module: {module}",
        f"group: {_short_group_code(group_id)}",
        f"group_id: {group_id}",
        f"type: {type_code}",
        f"doc_number: {doc_code}",
        f"title: {title}",
        f"target_id: {target_id}",
    ]
    if next_type:
        lines.append(f"next: {next_type}")
    lines.extend(["---", ""])
    return "\n".join(lines)


# Locale-branched copy for auto-approved instruction documents.
# The stored document title/body are NOT re-rendered through FE i18n — they are persisted
# verbatim in the .md and shown as-is — so the only place to honor the selected locale is
# here, at generation time. The earlier "delegate the locale-specific copy to i18n" design
# never materialized (no auto-approved i18n key exists), which left the
# unmanned continuous chain emitting Korean regardless of the chosen locale. The label
# itself is already localized by get_type_name; these tables localize the surrounding copy
# and drop the Korean subject particle for non-ko locales.
_AUTO_APPROVED_TITLE = {
    "ko": "{label} 승인",
    "ja": "{label} 承認",
    "en": "{label} approved",
}
_AUTO_APPROVED_BODY = {
    "ko": "{label} 가 승인되었습니다.",
    "ja": "{label} が承認されました。",
    "en": "{label} has been approved.",
}


def _auto_approved_title(label: str, locale: str) -> str:
    """Title for an auto-approved instruction document (R0001 #2 / 0048 D0004 §4-4).

    Locale-branched (ko/ja/en, group 0099 B0001); ``get_type_name`` already localizes the
    label, this localizes the surrounding copy. Unsupported locales fold to ko.
    """
    from flowgate.workspace.project.templates.provision import normalize_locale
    loc = normalize_locale(locale)
    return _AUTO_APPROVED_TITLE.get(loc, _AUTO_APPROVED_TITLE["ko"]).format(label=label)


def _auto_approved_body(label: str, locale: str) -> str:
    """Body line for an auto-approved instruction document.

    Locale-branched (ko/ja/en, group 0099 B0001). The Korean subject particle (i/ga) is
    only emitted in the ko branch; non-ko branches use natural copy. Unsupported → ko.
    """
    from flowgate.workspace.project.templates.provision import normalize_locale
    loc = normalize_locale(locale)
    return _AUTO_APPROVED_BODY.get(loc, _AUTO_APPROVED_BODY["ko"]).format(label=label)


def _canonical_doc_module(project_id: str, group_id: str, requested: Optional[str]) -> str:
    """Module a new document of ``group_id`` is numbered/stored under (v02gui.0012 0001-B item B)."""
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import module_identifiers
    return module_identifiers.canonical_group_module(
        project_id, db_groups.get_by_id(group_id), requested
    ) or "none"


@router.post("/related", status_code=201)
@require_permission("project.document.create")
def create_related_document(
    body: RelatedDocCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create a new related document (T180).

    - Assigns a number using D009 id_counter (numbering)
    - Automatically sets target_id to the current document's doc_id
    - Creates a default markdown file (template="default") or empty file (template="none")
    """
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title is required.")
    if len(title) > 100:
        raise HTTPException(status_code=422, detail="Title must be 100 characters or fewer.")
    if body.type_code not in _RELATED_ALLOWED_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"Disallowed document type: {body.type_code}. Allowed: {sorted(_RELATED_ALLOWED_TYPES)}",
        )
    if not body.group_id:
        raise HTTPException(status_code=422, detail="group_id is required.")
    if not body.target_id:
        raise HTTPException(status_code=422, detail="target_id is required.")
    # The access boundary resolves project_id/group_id but not target_id, so the target is
    # checked here the way next-empty checks prev_doc_id: it must exist and sit in the same
    # project and Flow, before a number is reserved or a file is written.
    target_doc = document_service.get_document(body.target_id)
    if target_doc is None:
        raise HTTPException(status_code=404, detail=f"Target document not found: {body.target_id}")
    if target_doc.get("project_id") != body.project_id:
        raise HTTPException(status_code=422, detail="project_id does not match the target document.")
    if target_doc.get("group_id") != body.group_id:
        raise HTTPException(status_code=422, detail="group_id does not match the target document.")

    _reject_if_group_ai_running({"group_id": body.group_id})

    # v02gui.0012: number, store and record the document under the group row's module, never
    # under whatever module the request carried (a stale one from before a Group rename
    # included) — one Flow keeps one id_counter row and one storage directory.
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import module_identifiers
    doc_module = module_identifiers.canonical_group_module(
        body.project_id, db_groups.get_by_id(body.group_id), body.module
    )

    # Assign a number using D009 id_counter (numbering)
    try:
        doc_code = numbering_service.reserve_document(
            group_id=body.group_id,
            doc_type=body.type_code,
            module=doc_module,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # full doc_id: {group_id}.{doc_code} (D013 canonical)
    doc_id = f"{body.group_id}.{doc_code}"

    # seq is the numeric part of doc_code
    numeric = doc_code_seq_text(doc_code)
    seq = int(numeric) if numeric is not None else 0

    # Create markdown file
    slug = _slugify_title(title)
    doc_file_path = storage_paths.document_path(
        project_id=body.project_id,
        group_code=body.group_id,
        doc_code=doc_code,
        filename=f"{slug}.md",
        module=doc_module,
        branch=_get_project_branch(body.project_id),
    )

    if body.template == "default":
        md_content = (
            f"---\n"
            f"title: {title}\n"
            f"type: {body.type_code}\n"
            f"doc_id: {doc_id}\n"
            f"target_id: {body.target_id}\n"
            f"---\n\n"
        )
    else:
        md_content = ""

    stored_file_path: Optional[str] = None
    try:
        doc_file_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
        stored_file_path = storage_paths.to_storage_relative(
            doc_file_path, body.project_id
        )
    except Exception:
        pass  # on file creation failure, continue with DB registration

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": body.project_id,
        "module": doc_module,
        "group_id": body.group_id,
        "type_code": body.type_code,
        "seq": seq,
        "title": title,
        "status": "draft",
        "target_id": body.target_id,
        "owner_id": current_user["user_id"],
        "file_path": stored_file_path,
    }

    doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
    # T823: transition non-root related docs to pending_review.
    if body.type_code.upper() not in WORKFLOW_ROOT_TYPES:
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        transition_document_review(
            doc_id=doc_id,
            action="submit",
            actor_user_id=current_user["user_id"],
            user_permissions={"document.update"},
        )
        from flowgate.workspace.document.repository import documents as _db_docs
        refreshed = _db_docs.get_by_id(doc_id)
        if refreshed is not None:
            doc = refreshed
    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(body.target_id, current_user["user_id"])
    return {"data": doc, "doc_id": doc_id}

@router.post("/next-empty", status_code=201)
@require_permission("project.document.create")
def create_next_empty_document(
    request: Request,
    body: NextEmptyDocumentCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create an empty document corresponding to the current workflow head.

    For types other than M, the document is registered in a review-pending state
    rather than immediately marked as complete.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
    from flowgate.infra.db.connection import get_store, now_iso

    title = (body.title or "").strip()
    type_code = (body.type_code or "").strip().upper()
    if type_code == WORK_PLAN_TYPE:
        raise HTTPException(status_code=410, detail={"code": "work_plan_retired"})
    # v02gui.0012: the group's permanent module key wins over the request's module.
    module = _canonical_doc_module(body.project_id, body.group_id, body.module)
    if type_code != WORK_PLAN_TYPE and not title:
        raise HTTPException(status_code=422, detail="Title is required.")
    if type_code != WORK_PLAN_TYPE and len(title) > 100:
        raise HTTPException(status_code=422, detail="Title must be 100 characters or fewer.")
    if type_code in {"AC", "RJ", "V", "C"}:
        raise HTTPException(status_code=422, detail=f"Cannot create an empty document for type: {type_code}")
    # a TSR is assembled by test_run_service out of a finished
    # run, so there is no such thing as an empty one to fill in. Until now the type list above
    # did not name it and the head-type comparison below happily passed a TSR request through
    # (head=TSR, requested=TSR), which is how a hand-made TSR took the slot the run was going
    # to fill. Refused HERE — before the number is reserved, the file is written, the document
    # row is created and the workflow slot is bound — so a refused request leaves nothing
    # behind. The official assembly path does not come through this route.
    if is_server_assembled_type(type_code):
        raise HTTPException(
            status_code=422,
            detail=(
                f"{type_code} is assembled by the server from a test run and cannot be "
                "created as an empty document. Run the test on the approved TS document."
            ),
        )

    prev_doc = document_service.get_document(body.prev_doc_id)
    if prev_doc is None:
        raise HTTPException(status_code=404, detail=f"Previous document not found: {body.prev_doc_id}")
    if prev_doc.get("project_id") != body.project_id:
        raise HTTPException(status_code=422, detail="project_id does not match the previous document.")
    if prev_doc.get("group_id") != body.group_id:
        raise HTTPException(status_code=422, detail="group_id does not match the previous document.")
    _reject_if_group_ai_running(prev_doc)
    _reject_if_revert_pending(prev_doc)

    # prev_doc may be the sequence root OR a produced child (the just-approved doc the
    # FE navigated to). Resolve the owning sequence either way (the earlier implementation — creating
    # from a child gave seq=None → 422 "Workflow is not defined.").
    seq = _db_wfseq.get_sequence_for_member_doc(body.prev_doc_id)
    if seq is None:
        raise HTTPException(status_code=422, detail="Workflow is not defined.")

    head = _db_wfseq.get_effective_head(seq["id"])
    if head is None:
        raise HTTPException(status_code=409, detail="No next workflow step exists.")
    head_type = str(head.get("type") or "").upper()
    if head_type != type_code:
        raise HTTPException(
            status_code=409,
            detail=f"Current next step is {head_type}. Requested type: {type_code}",
        )
    result_doc_id = head.get("result_doc_id")
    result_review = head.get("result_doc_review_status")
    if result_doc_id is not None and result_review != "approved":
        raise HTTPException(
            status_code=409,
            detail="Workflow step has already been created.",
        )

    # (RC1): a TR2 cannot exist without its source root. Make sure of it
    # here — provisioning a not-yet-ready group worktree synchronously — BEFORE the
    # number is reserved and anything is written, so a refusal leaves nothing behind and
    # tells the client whether a retry can help (retryable + public reason).
    if type_code == "TR2":
        from flowgate.delivery.report.tr2 import service as _tr2_pre
        try:
            _tr2_pre.ensure_source_root(body.project_id, body.group_id)
        except _tr2_pre.Tr2ValidationError as exc:
            return _tr2_error_response(exc)

    try:
        doc_code = numbering_service.reserve_document(
            group_id=body.group_id,
            doc_type=type_code,
            module=module,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    doc_id = f"{body.group_id}.{doc_code}"
    next_type = _next_workflow_type(seq["id"], head["id"])
    # a work plan's canonical form is JSON, not Markdown (decision 2).
    # Writing a Markdown skeleton here when the head slot is WP creates the document but its
    # reader cannot open it, leaving "this work plan cannot be opened as a table" on screen (user report).
    is_work_plan = type_code == WORK_PLAN_TYPE
    from flowgate.flow.workplan.plan import service as _wp
    # a TR2 is a canonical JSON proposal too. This route used to register a
    # Markdown skeleton for it, which the TR2 reader then failed to open ("No such file ...
    # _document.json"). Its row now names the canonical file, and the canonical writer
    # creates that file as revision 1 once the slot is registered (same writer as inbox).
    is_tr2 = type_code == "TR2"
    from flowgate.delivery.report.tr2 import service as _tr2

    wp_plan = (
        _wp.auto_plan_body(body.project_id, _db_wfseq.get_sequence_items(seq["id"]))
        if is_work_plan else None
    )
    wp_title_locale = (
        _wp.resolve_title_locale(creation_locale=request.headers.get("x-locale"))
        if is_work_plan else None
    )
    if wp_plan is not None and wp_title_locale is not None:
        title = _wp.derived_title(wp_plan, wp_title_locale)

    doc_file_path = storage_paths.document_path(
        project_id=body.project_id,
        group_code=body.group_id,
        doc_code=doc_code,
        filename=(_wp.DOCUMENT_FILENAME if is_work_plan
                  else _tr2.DOCUMENT_FILENAME if is_tr2 else "document.md"),
        module=module,
        branch=_get_project_branch(body.project_id),
    )

    try:
        if is_tr2:
            pass  # Written by tr2_service.create inside the transaction below.
        elif is_work_plan:
            # This path has no create dialog, so no user-chosen quantities or providers. Rather
            # than inventing them it reads from what is already settled — quantities from this
            # group's workflow sequence, providers from the project's run chain and per-doc-type table (work_plan_service.auto_plan_body).
            _wp.write_body_atomically(
                doc_file_path,
                wp_plan,
            )
        else:
            md_content = _build_next_empty_content(
                project_id=body.project_id,
                module=module,
                group_id=body.group_id,
                type_code=type_code,
                doc_code=doc_code,
                title=title,
                target_id=body.prev_doc_id,
                next_type=next_type,
            )
            doc_file_path.parent.mkdir(parents=True, exist_ok=True)
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create document file: {exc}") from exc

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": body.project_id,
        "module": module,
        "group_id": body.group_id,
        "type_code": type_code,
        "seq": seq_no,
        "title": title,
        "status": "draft",
        "target_id": body.prev_doc_id,
        "triggered_by": body.prev_doc_id,
        "owner_id": current_user["user_id"],
        "file_path": storage_paths.to_storage_relative(doc_file_path, body.project_id),
    }
    if is_tr2:
        # tr2_service derives the canonical path from the row; keep it on this branch directory.
        data["branch"] = _get_project_branch(body.project_id)
    if is_work_plan:
        # The marker the work-plan screen reads as "a human-created plan". Same value as the create-dialog path.
        data["meta"] = _json.dumps({"work_plan": {"origin": "human", "title_locale": wp_title_locale}}, ensure_ascii=False)

    try:
        store = get_store()
        with store.transaction():
            doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
            if type_code in AUTO_COMPLETE_TYPES:
                _db_wfseq.set_item_result_doc_id(head["id"], doc["doc_id"])
                from flowgate.workspace.document.repository import documents as _db_docs
                _db_docs.update(doc["doc_id"], {"doc_review_status": "approved"})
                # NOTE: do NOT silently finalize here even when this memo fills the
                # last pending slot. AC (final approval) is an explicit review step
                # (M042 §3.1 — PM rejected silent wf_done). With no pending slots
                # left, head resolution surfaces AC/pending so the final-approval
                # screen appears; wf_done is set only when AC is approved.
            else:
                from flowgate.flow.workflow.pipeline.service import (
                    register_workflow_result,
                    transition_document_review,
                )
                register_workflow_result(
                    item_id=head["id"],
                    registered_path=storage_paths.to_storage_relative(
                        doc_file_path, body.project_id
                    ),
                    registered_doc_id=doc["doc_id"],
                    registered_at=now_iso(),
                    actor_user_id=current_user["user_id"],
                )
                # DB004 §6.1: doc_review_status transitions go through transition_document_review()
                transition_document_review(
                    doc_id=doc["doc_id"],
                    action="submit",
                    actor_user_id=current_user["user_id"],
                    user_permissions={"document.update"},
                )
                if is_tr2:
                    _tr2.create(doc["doc_id"], _tr2.initial_body(doc["doc_id"]),
                                actor=current_user["user_id"])
                from flowgate.workspace.document.repository import documents as _db_docs
                refreshed = _db_docs.get_by_id(doc["doc_id"])
                if refreshed is not None:
                    doc = refreshed
            # (form ②): attach AI queries in the SAME transaction
            # so a failure rolls them back with the document (+ .md unlink below).
            if body.questions:
                from flowgate.workspace.question import q as q_service
                doc["question_precheck"] = q_service.add_questions(
                    doc_id=doc["doc_id"],
                    questions=[q.model_dump() for q in body.questions],
                    asker_kind="ai",
                    project_id=body.project_id,
                    document_accompanied=True,
                )
            if is_work_plan:
                # next-empty has no later body synthesis. Snapshot the
                # canonical JSON written above, inside the creation transaction.
                _wp.ensure_revision_snapshot(
                    doc,
                    doc_file_path,
                    created_by=current_user["user_id"],
                    revision_no=0,
                )
    except Exception as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
            if is_tr2:
                document_write_ports.write_gate("paths", [_tr2.snapshot_path(data, 1)], lambda: _tr2.snapshot_path(data, 1).unlink(missing_ok=True))
        except OSError:
            pass
        if isinstance(exc, _tr2.Tr2ValidationError):
            return _tr2_error_response(exc)
        from flowgate.flow.workflow.pipeline.service import WorkflowSlotConflictError
        if isinstance(exc, WorkflowSlotConflictError):
            # (RC2): an identified workflow conflict, never a bare 500.
            return JSONResponse(status_code=409, content=exc.body())
        raise

    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(body.prev_doc_id, current_user["user_id"])
    return {"data": doc, "doc_id": doc_id, "stored_path": str(doc_file_path)}


def _tr2_error_response(exc) -> JSONResponse:
    from flowgate.delivery.report.tr2.errors import TR2_ERRORS as _TR2_ERRORS, error_payload
    return JSONResponse(status_code=_TR2_ERRORS[exc.code].http_status,
                        content=error_payload(exc.code, details=exc.details))


@router.get("/next-empty/preflight")
@require_permission("project.document.create")
def preflight_next_empty_document(
    prev_doc_id: str = Query(...),
    type_code: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Would ``POST /next-empty`` for this type be refused for a reason a retry cannot fix?

    0660 T0004 §1.2: a git-off project with no ``src/<project_name>/<branch>`` can never
    get a TR2, however often the user presses [생성]. The create dialog asks here when it
    opens, so the operator guidance shows up front instead of after a failed attempt.
    Read-only: a git-on group whose worktree is not ready yet answers ``ok`` because the
    create path provisions it itself (§1.1); nothing is ensured or reserved here.
    """
    if (type_code or "").strip().upper() != "TR2":
        return {"ok": True}
    prev_doc = document_service.get_document(prev_doc_id)
    if prev_doc is None:
        raise HTTPException(status_code=404, detail=f"Previous document not found: {prev_doc_id}")
    from flowgate.delivery.report.tr2 import service as _tr2_pre
    from flowgate.delivery.report.tr2.errors import error_payload
    try:
        _tr2_pre.resolve_source_root(prev_doc.get("project_id"), prev_doc.get("group_id"))
    except _tr2_pre.Tr2ValidationError as exc:
        if exc.code == "tr2_git_unavailable":
            return {"ok": True, "provisioning": True}
        return {"ok": False, "error": error_payload(exc.code, details=exc.details)}
    return {"ok": True}


class NextApprovedError(Exception):
    """Raised by :func:`create_next_approved_core`, carrying the HTTP status the caller

    should surface. The HTTP router translates it to an ``HTTPException`` (preserving the
    original 0048 status codes); the continuous-chain caller (workflow_decision_service)
    translates it to a plain error so the unmanned run pauses honestly instead of 500ing.
    """

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# a WorkPlan N/T step carries its instruction document as the step's
# pre-instruction -- the attached Markdown file and/or the directly written text.  Both the
# automatic AI-invoke path (advance_workflow -> _auto_complete_instruction_heads) and the
# manual [승인 문서 생성] path expand exactly that document into the canonical N/T body.
#
# (historical final contract, rej_01M3AVQVHD6PSTBE): steps.note was
# NEVER a body source, because copying it produced a self-referential document (0611
# "a work order that says: write a work order"). A WorkPlan N/T step with no
# instruction document had nothing to expand and stayed the authoring hop --
# manual [승인지시서 생성] answered 409 instead of inventing a body.
#
# (explicit human override, NOT a regression fix): the user re-confirmed the
# risk and asked for a new source priority --
#   instruction file/pre_instruction_text > steps[].note > legacy generated instruction
# -- so a WorkPlan step with no instruction document now falls back to its note, and only
# falls back further to the legacy generated instruction when both are absent. When an
# instruction document IS present, the note is never merged into its body (file/text wins
# alone). This changes manual and auto_approved; ai_direct is unaffected (§6).
WORK_PLAN_INSTRUCTION_CONTENT_SOURCE = "work_plan_instruction_document"
WORK_PLAN_STEP_NOTE_CONTENT_SOURCE = "work_plan_step_note"
WORK_PLAN_LEGACY_CONTENT_SOURCE = "work_plan_legacy_generated"
# the composition rule lives in one place, shared with the v0.2 work plan deploy.
from flowgate.flow.workplan.plan.instruction_text import (  # noqa: E402
    EXTRA_HEADING as _WORK_PLAN_INSTRUCTION_EXTRA_HEADING,
    LEADING_FRONTMATTER_RE as _LEADING_FRONTMATTER_RE,
    instruction_body as _shared_instruction_body,
    instruction_document as _shared_instruction_document,
)


def _work_plan_instruction_document(head: dict) -> Optional[dict]:
    """Resolve the instruction document a WorkPlan N/T row carries, or ``None``.

    The attachment reference is validated through the same fail-closed resolver the worker
    hop uses (0554 T0014 §5) and then read from the attachment jail; a broken reference is a
    409 rather than a silently shorter instruction.
    """
    from flowgate.flow.workplan.plan import attachment as _wpa

    try:
        pre = _wpa.resolve_pre_instruction(head)
        if not pre:
            return None
        attachment = pre.get("attachment")
        attachment_text = _wpa.read_reference_text(attachment) if attachment else None
    except _wpa.PreInstructionAttachmentError as exc:
        raise NextApprovedError(409, f"WorkPlan instruction file is not readable: {exc.code}") from exc
    return _shared_instruction_document(pre.get("text"), attachment, attachment_text)


def _work_plan_instruction_body(title: str, document: dict, locale: str) -> str:
    """Compose the canonical Markdown: the instruction file first, then the written text."""
    return _shared_instruction_body(title, document, locale)


def _work_plan_step_note(head: dict) -> Optional[str]:
    """Return a WorkPlan step's one-line note, normalized, or ``None`` when blank.

    0614 T0004 human override: when a WorkPlan step carries no instruction document
    (neither pre_instruction_text nor an attached file), this note becomes the canonical
    N/T body source instead of leaving the step as an authoring hop -- the 0611 B0001
    self-referential-document risk (rej_01M3AVQVHD6PSTBE) is accepted here as a deliberate,
    superseding human decision, not reintroduced by accident. When an instruction document
    IS present, this function's result is never consulted (file/text wins alone).
    """
    from flowgate.flow.workplan.plan.sequence import normalize_note

    if not head:
        return None
    return normalize_note(head.get("note")) or None


def _work_plan_step_note_body(title: str, note: str) -> str:
    """Compose the canonical Markdown body from a WorkPlan step's one-line note.

    0611 B0001 rejected copying this exact note into a T/N body because it produced a
    self-referential document ("a work order that says: write a work order"). 0614 T0004
    explicitly re-allows it as the fallback source when the step has no instruction
    document -- see rej_01M3AVQVHD6PSTBE for why this was once forbidden.
    """
    body = note.strip()
    if not body.lstrip().startswith("#"):
        body = f"# {title}\n\n{body}"
    return body.rstrip() + "\n"


def _work_plan_instruction_descriptor(sequence_id: int, head: dict) -> Optional[dict]:
    """Return the durable WP instruction snapshot for ``head``, or ``None`` for legacy N/T.

    Raises ``NextApprovedError(409)`` when ``head`` records a card whose key cannot be
    resolved (NR0003 O6): no descriptor is better than one naming another card.

    The sequence already stores the WorkPlan document/revision identity independently from
    execution metadata.  The step key is reconstructed from that revision's same-type slot
    order; WorkPlan keys are canonical ``<type>#<ordinal>`` values.  No live WorkPlan body is
    read, so a later WP edit cannot change the approved logical-step identity.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq

    type_code = str(head.get("type") or "").upper()
    source_doc_id = str(head.get("source_doc_id") or "").strip()
    try:
        source_revision_no = int(head.get("source_revision_no"))
    except (TypeError, ValueError):
        return None
    if type_code not in INSTRUCTION_AUTO_TYPES or not source_doc_id:
        return None
    source_doc = document_service.get_document(source_doc_id)
    if source_doc is None or str(source_doc.get("type_code") or "").upper() != WORK_PLAN_TYPE:
        return None

    # a row that records its card takes the key that card had in
    # the revision the row was poured from. Counting same-type rows of one revision (below)
    # is only for rows poured before card ids existed (card id NULL): for a row with a card
    # it could name another card's key, so a key that cannot be read from the snapshot (or
    # from a retired row's own marker) refuses the materialization instead.
    card_id = head.get("source_wp_card_id")
    if card_id:
        from flowgate.flow.workplan.plan import card_identity as _cards

        if _cards.is_retired_value(card_id):
            card_key = _cards.retired_marker_key(card_id, source_revision_no)
        else:
            try:
                card_key = _cards.step_key_for_card(source_doc, source_revision_no, card_id, type_code)
            except Exception:  # noqa: BLE001 — an unreadable snapshot is a missing key
                _log.warning(
                    "work plan card key lookup failed: wp=%s rev=%s card=%s",
                    source_doc_id, source_revision_no, card_id, exc_info=True,
                )
                card_key = None
        if not card_key or not card_key.startswith(type_code + "#"):
            raise NextApprovedError(
                409,
                f"WorkPlan step key for card {card_id} cannot be resolved "
                f"in {source_doc_id} revision {source_revision_no}.",
            )
        return {
            "source_wp_doc_id": source_doc_id,
            "source_wp_revision_no": source_revision_no,
            "source_wp_step_key": card_key,
            "idempotency_key": f"{source_doc_id}:{source_revision_no}:{card_key}",
        }

    same_type = []
    for item in _db_wfseq.get_sequence_items(sequence_id) or []:
        try:
            item_revision_no = int(item.get("source_revision_no"))
        except (TypeError, ValueError):
            continue
        if (
            str(item.get("type") or "").upper() == type_code
            and str(item.get("source_doc_id") or "") == source_doc_id
            and item_revision_no == source_revision_no
        ):
            same_type.append(item)
    head_id = head.get("id")
    head_seq = head.get("item_seq")
    ordinal = next(
        (
            index for index, item in enumerate(same_type, start=1)
            if (head_id is not None and item.get("id") == head_id)
            or (head_id is None and item.get("item_seq") == head_seq)
        ),
        None,
    )
    if ordinal is None:
        return None
    step_key = f"{type_code}#{ordinal}"
    return {
        "source_wp_doc_id": source_doc_id,
        "source_wp_revision_no": source_revision_no,
        "source_wp_step_key": step_key,
        "idempotency_key": f"{source_doc_id}:{source_revision_no}:{step_key}",
    }


def _build_work_plan_instruction_content(
    *,
    project_id: str,
    module: str,
    group_id: str,
    type_code: str,
    doc_code: str,
    title: str,
    target_id: str,
    next_type: str,
    materialization: dict,
    content_source: str,
    body: str,
    attachment: Optional[dict] = None,
) -> str:
    """Build the canonical N/T: WP provenance header + an already-resolved body.

    ``content_source`` and ``body`` are resolved by the caller from the 0614 T0004 source
    priority (instruction file/pre_instruction_text > steps[].note > legacy generated
    instruction) -- this function only stitches the provenance header on top so every
    WorkPlan-materialized document (whichever source won) carries the same idempotency
    marker and can be recognized on re-entry (_materialized_document_matches).
    """
    header = _build_next_empty_content(
        project_id=project_id,
        module=module,
        group_id=group_id,
        type_code=type_code,
        doc_code=doc_code,
        title=title,
        target_id=target_id,
        next_type=next_type,
    )
    close_at = header.rfind("---\n")
    provenance_lines = [
        f"source_wp_doc_id: {_json.dumps(materialization['source_wp_doc_id'], ensure_ascii=False)}",
        f"source_wp_revision_no: {int(materialization['source_wp_revision_no'])}",
        f"source_wp_step_key: {_json.dumps(materialization['source_wp_step_key'], ensure_ascii=False)}",
        f"materialization_key: {_json.dumps(materialization['idempotency_key'], ensure_ascii=False)}",
        f"content_source: {content_source}",
    ]
    if isinstance(attachment, dict):
        provenance_lines.append(
            "source_wp_attachment: "
            + _json.dumps(attachment, ensure_ascii=False, separators=(",", ":"))
        )
    header = header[:close_at] + "\n".join(provenance_lines) + "\n" + header[close_at:]
    return header + body


def _materialized_document_matches(doc: dict, materialization: dict) -> bool:
    """Verify an occupied slot belongs to the exact WP revision/step idempotency key."""
    try:
        content = _document_file_path(doc).read_text(encoding="utf-8")
    except (HTTPException, OSError, UnicodeError):
        return False
    marker = "materialization_key: " + _json.dumps(
        materialization["idempotency_key"], ensure_ascii=False
    )
    return marker in content


_CONTENT_SOURCE_LINE_RE = _re.compile(r"(?m)^content_source:\s*(\S+)\s*$")


def _document_content_source(doc: dict) -> Optional[str]:
    """Read the ``content_source:`` provenance line back off a materialized document."""
    try:
        content = _document_file_path(doc).read_text(encoding="utf-8")
    except (HTTPException, OSError, UnicodeError):
        return None
    match = _CONTENT_SOURCE_LINE_RE.search(content)
    return match.group(1) if match else None


def materialize_work_plan_instruction(
    *,
    project_id: str,
    group_id: str,
    module: str,
    prev_doc_id: str,
    sequence_id: int,
    head: dict,
    actor_user_id: str,
    approver_perms: set,
    locale: str = "ko",
) -> dict:
    """Materialize a WP-authored N/T, delegating legacy heads to the fixed template.

    Idempotency is the logical ``WP doc_id + revision_no + step key`` embedded in the
    canonical document.  Re-entry on an occupied slot reuses that document only when its
    marker matches; a different occupant is a conflict and is never overwritten.
    A WP result reports ``content_source``: ``WORK_PLAN_INSTRUCTION_CONTENT_SOURCE`` when
    the body is the step's instruction file/pre_instruction_text,
    ``WORK_PLAN_STEP_NOTE_CONTENT_SOURCE`` when it fell back to the step's one-line note
    (0614 T0004 override of the 0611 rej_01M3AVQVHD6PSTBE contract), or
    ``WORK_PLAN_LEGACY_CONTENT_SOURCE`` when neither was present.
    """
    materialization = _work_plan_instruction_descriptor(sequence_id, head)
    if materialization is None:
        return create_next_approved_core(
            project_id=project_id,
            group_id=group_id,
            module=module,
            prev_doc_id=prev_doc_id,
            type_code=str(head.get("type") or ""),
            actor_user_id=actor_user_id,
            approver_perms=approver_perms,
            locale=locale,
        )
    result_doc_id = head.get("result_doc_id")
    if result_doc_id:
        existing = document_service.get_document(str(result_doc_id))
        if existing is not None and _materialized_document_matches(existing, materialization):
            return {
                "data": existing,
                "doc_id": existing.get("doc_id"),
                "stored_path": existing.get("file_path"),
                "materialization": materialization,
                "content_source": (
                    _document_content_source(existing) or WORK_PLAN_INSTRUCTION_CONTENT_SOURCE
                ),
                "idempotent_reuse": True,
            }
        raise NextApprovedError(409, "Workflow slot is occupied by a different document.")
    # (human rejection): review necessity is the effective review_count,
    # NOT reviewer_provider_id presence. A WorkPlan row may carry review_count > 0 with
    # reviewer_provider_id = null — "use the project default reviewer" — and
    # resolve_reviewer() already falls back to that default when no reviewer is stored.
    # Gating on reviewer_provider_id here skipped instruction review entirely for that
    # valid configuration.
    from flowgate.ai.invoke.engine import review as review_gate

    created = create_next_approved_core(
        project_id=project_id,
        group_id=group_id,
        module=module,
        prev_doc_id=prev_doc_id,
        type_code=str(head.get("type") or ""),
        actor_user_id=actor_user_id,
        approver_perms=approver_perms,
        locale=locale,
        _work_plan_materialization=materialization,
        _approve_immediately=review_gate.normalize_review_count(head.get("review_count")) == 0,
    )
    created["materialization"] = materialization
    created.setdefault("content_source", WORK_PLAN_INSTRUCTION_CONTENT_SOURCE)
    created["idempotent_reuse"] = False
    return created


def create_next_approved_core(
    *,
    project_id: str,
    group_id: str,
    module: str,
    prev_doc_id: str,
    type_code: str,
    actor_user_id: str,
    approver_perms: set,
    locale: str = "ko",
    _work_plan_materialization: Optional[dict] = None,
    _approve_immediately: bool = True,
) -> dict:
    """Create + approve an instruction document (N | T) for the current head.

    Extracted from the ``POST /next-approved`` handler (0048) so the same create-and-approve
    mechanics are reusable off the HTTP path — specifically by the unmanned continuous chain
    (group 0092 / NR0003 option B), which auto-completes instruction-series steps server-side
    instead of spending an AI worker cycle on them. Title/body are server-generated from the
    type label (P0005 §2-2 / D-B); the approve transition is enforced with ``approver_perms``
    (resolved by the caller from the SAME resolver the live approve button uses — P0005 §4,
    approve is never bypassed). Emits doc-created SSE so the auto-generated "<type> approval" appears
    in the UI without a worker-action push (NR0003 §notifications).

    Raises :class:`NextApprovedError` (status_code + detail) on every rejection so callers can
    map it to their own surface. Returns ``{"data", "doc_id", "stored_path"}`` on success.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.document.repository.document_type_labels import get_type_name
    from flowgate.flow.workflow.pipeline.service import (
        TransitionError,
        register_workflow_result,
        transition_document_review,
    )

    type_code = (type_code or "").strip().upper()
    module = module or "none"

    #  Type whitelist — stronger than next-empty's blacklist.
    # AC is excluded naturally (AC ∉ {N,T}, the design). TS removed:
    # a test-scenario directive is token-issued (AI authors it), never auto-approved.
    if type_code not in {"N", "T", "T2"}:
        raise NextApprovedError(422, f"Auto-approved document not allowed for type: {type_code}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_type(type_code):
        # F99-5: a new T2 instruction would open a TR2 apply proposal; TR2 is retired.
        raise NextApprovedError(retirement.http_status(),
                                f"{retirement.RETIRED_CODE}: T2 instructions are retired (TR2 is read-only)")

    # (G2) Shared guards — replicated from next-empty (documents.py next-empty path)
    # for behavior parity and next-empty regression = 0.
    prev_doc = document_service.get_document(prev_doc_id)
    if prev_doc is None:
        raise NextApprovedError(404, f"Previous document not found: {prev_doc_id}")
    if prev_doc.get("project_id") != project_id:
        raise NextApprovedError(422, "project_id does not match the previous document.")
    if prev_doc.get("group_id") != group_id:
        raise NextApprovedError(422, "group_id does not match the previous document.")

    # prev_doc may be the sequence root OR a produced child (parity with next-empty;
    # ). Resolve the owning sequence either way.
    seq = _db_wfseq.get_sequence_for_member_doc(prev_doc_id)
    if seq is None:
        raise NextApprovedError(422, "Workflow is not defined.")

    head = _db_wfseq.get_effective_head(seq["id"])
    if head is None:
        raise NextApprovedError(409, "No next workflow step exists.")
    head_type = str(head.get("type") or "").upper()
    if head_type != type_code:
        raise NextApprovedError(409, f"Current next step is {head_type}. Requested type: {type_code}")
    result_doc_id = head.get("result_doc_id")
    result_review = head.get("result_doc_review_status")
    if result_doc_id is not None and result_review != "approved":
        raise NextApprovedError(409, "Workflow step has already been created.")

    # Every creation entry point (managed /next-approved and unmanned continuation) reads
    # the same WP materialization descriptor.  The HTTP request still accepts no title or
    # content; this is an internal, provenance-gated replacement for the generic template.
    if _work_plan_materialization is None:
        _work_plan_materialization = _work_plan_instruction_descriptor(seq["id"], head)

    # (G3) Approve permission check — block with 403 BEFORE reserving a number (avoid
    # wasting a doc number). The caller resolves the real/effective permission set via the
    # same resolver as the live approve action; approve must never be bypassed with a
    # hardcoded set. A non-approver still gets 403.
    if "document.approve" not in (approver_perms or set()):
        raise NextApprovedError(403, "document.approve permission is required.")

    # (T1) The public/generic path keeps its fixed server template.  Only the private
    # WorkPlan materializer may supply a canonical instruction snapshot.
    label = get_type_name(type_code, locale)
    materialization = (
        dict(_work_plan_materialization)
        if isinstance(_work_plan_materialization, dict)
        else None
    )
    content_source: Optional[str] = None
    work_plan_body: Optional[str] = None
    work_plan_attachment: Optional[dict] = None
    if materialization is not None:
        step_key = str(materialization.get("source_wp_step_key") or "")
        if not step_key.startswith(type_code + "#"):
            raise NextApprovedError(422, "WorkPlan materialization type/step mismatch.")
        # (human override of the 0611 rej_01M3AVQVHD6PSTBE final contract):
        # instruction file/pre_instruction_text > steps[].note > legacy generated
        # instruction. the regression rejected copying the note into the body because it
        # produced a self-referential document; the note is still never merged behind an
        # instruction document -- that risk stands only when there is nothing else to use.
        instruction_document = _work_plan_instruction_document(head)
        gen_title = f"{label} — {step_key}"
        gen_body = None
        if instruction_document is not None:
            content_source = WORK_PLAN_INSTRUCTION_CONTENT_SOURCE
            work_plan_body = _work_plan_instruction_body(gen_title, instruction_document, locale)
            work_plan_attachment = instruction_document.get("attachment")
        else:
            step_note = _work_plan_step_note(head)
            if step_note:
                content_source = WORK_PLAN_STEP_NOTE_CONTENT_SOURCE
                work_plan_body = _work_plan_step_note_body(gen_title, step_note)
            else:
                content_source = WORK_PLAN_LEGACY_CONTENT_SOURCE
                work_plan_body = _auto_approved_body(label, locale)
    else:
        gen_title = _auto_approved_title(label, locale)
        gen_body = _auto_approved_body(label, locale)

    try:
        doc_code = numbering_service.reserve_document(
            group_id=group_id,
            doc_type=type_code,
            module=module,
        )
    except ValueError as exc:
        raise NextApprovedError(400, str(exc)) from exc

    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    doc_id = f"{group_id}.{doc_code}"
    next_type = _next_workflow_type(seq["id"], head["id"])
    doc_file_path = storage_paths.document_path(
        project_id=project_id,
        group_code=group_id,
        doc_code=doc_code,
        filename="document.md",
        module=module,
        branch=_get_project_branch(project_id),
    )
    if materialization is not None:
        md_content = _build_work_plan_instruction_content(
            project_id=project_id,
            module=module,
            group_id=group_id,
            type_code=type_code,
            doc_code=doc_code,
            title=gen_title,
            target_id=prev_doc_id,
            next_type=next_type,
            materialization=materialization,
            content_source=content_source,
            body=work_plan_body,
            attachment=work_plan_attachment,
        )
    else:
        md_content = _build_next_empty_content(
            project_id=project_id,
            module=module,
            group_id=group_id,
            type_code=type_code,
            doc_code=doc_code,
            title=gen_title,
            target_id=prev_doc_id,
            next_type=next_type,
        ) + str(gen_body) + "\n"

    try:
        doc_file_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
    except OSError as exc:
        raise NextApprovedError(500, f"Failed to create document file: {exc}") from exc

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": project_id,
        "module": module,
        "group_id": group_id,
        "type_code": type_code,
        "seq": seq_no,
        "title": gen_title,
        "status": "draft",
        "target_id": prev_doc_id,
        "triggered_by": prev_doc_id,
        "owner_id": actor_user_id,
        "file_path": storage_paths.to_storage_relative(doc_file_path, project_id),
    }

    # (TX) create → register slot → submit → approve, in a single transaction.
    # On any failure: roll back the DB and unlink the .md file (next-empty pattern).
    try:
        store = get_store()
        with store.transaction():
            doc = document_service.create_document(data, actor_user_id=actor_user_id)
            # D-C: NOT the M direct-write shortcut. Register the slot fully
            # and go through the state machine (submit → approve) so the slot meta,
            # audit log and permission check are preserved (N/T/TS are real steps).
            register_workflow_result(
                item_id=head["id"],
                registered_path=storage_paths.to_storage_relative(
                    doc_file_path, project_id
                ),
                registered_doc_id=doc["doc_id"],
                registered_at=now_iso(),
                actor_user_id=actor_user_id,
            )
            # '' → pending_review. submit is mechanical (creator == author), so the
            # hardcoded {"document.update"} is kept (mirrors next-empty).
            transition_document_review(
                doc_id=doc["doc_id"],
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
                locale=locale,
            )
            # WP-materialized instructions with their own reviewer stop here. The existing
            # document review gate owns pass/reject/rework and advances only after approval.
            # Legacy instructions and reviewer-less WP instructions retain the fast path.
            if _approve_immediately:
                transition_document_review(
                    doc_id=doc["doc_id"],
                    action="approve",
                    actor_user_id=actor_user_id,
                    user_permissions=approver_perms,
                    locale=locale,
                )
            refreshed = _db_docs.get_by_id(doc["doc_id"])
            if refreshed is not None:
                doc = refreshed
    except NextApprovedError:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise
    except PermissionError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(403, str(exc)) from exc
    except TransitionError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(409, str(exc)) from exc
    except ValueError as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise NextApprovedError(422, str(exc)) from exc
    except Exception:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        raise

    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(prev_doc_id, actor_user_id)

    # doc-created SSE so the auto-generated "<type> approval" instruction appears in the explorer /
    # group view without an F5. broadcast (audience="*") + threadsafe because this runs from
    # a sync worker thread (mirrors the conversation-turn publish). Best-effort: a push
    # failure must never undo the already-committed document.
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        for _evt in (
            FlowEvent(
                event_type=EventType.DOCUMENT_EXPLORER_REFRESH,
                payload={
                    "operation": "created",
                    "doc_id": doc_id,
                    "type": type_code,
                    "title": gen_title,
                    "status": doc.get("status"),
                    "revision_no": 0,
                    # this auto-generated "<type> approval" head is the
                    # auto-advance target document N0004 asked the explorer to pinpoint
                    # AND select — not merely refresh. Carry an explicit select intent so
                    # the FE can distinguish "select this" from a plain "refresh". The
                    # exact doc_id is already present (§4-3), so no extra lookup is needed;
                    # what was missing was the intent, which these two fields supply.
                    # Additive / back-compatible: a client that ignores them behaves
                    # exactly as before (a normal created refresh), and only the
                    # auto-generated next-step head carries select=True, so ordinary
                    # created/updated refreshes never make the selection "jump".
                    "select": True,
                    "focus_reason": "auto_advance",
                },
                audience="*",
                project=project_id,
                group_id=group_id,
                doc_id=doc_id,
            ),
            FlowEvent(
                event_type=EventType.GROUP_VIEW_REFRESH,
                payload={"group_id": group_id, "reason": "document_added"},
                audience="*",
                project=project_id,
                group_id=group_id,
                doc_id=doc_id,
            ),
        ):
            broadcast_event_threadsafe(_evt)
    except Exception as _sse_exc:  # pragma: no cover - defensive
        _log.warning("[next-approved] doc-created SSE publish failed (ignored): %s", _sse_exc)

    return {
        "data": doc,
        "doc_id": doc_id,
        "stored_path": str(doc_file_path),
        "content_source": content_source,
    }


@router.post("/next-approved", status_code=201)
@require_permission("project.document.create")
def create_next_approved_document(
    body: NextApprovedDocumentCreate,
    request: Request,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create an auto-approved instruction document for the current workflow head.

    R0001 #2 (group 0048): when the next step is N | T | T2, create a document and
    approve it in the same transaction. Thin HTTP wrapper over
    :func:`create_next_approved_core` (group 0092: the same core also drives the
    unmanned continuous chain). Title/body are generated by the server from the type
    label (P0005 §2-2 / D-B). The approve transition is enforced with the caller's
    *real* permissions (P0005 §4) — FE hiding the menu item is not the source of truth.
    """
    # Permission source of truth = the SAME resolver the live approve button uses
    # (workflow router `_get_user_permissions`, the TR059 is_admin-based stub). The
    # real RBAC tables (user_project_roles / role_permissions) are unpopulated in
    # the live system, so permission_service.get_user_permissions returns ∅ for an
    # is_admin reviewer → every approve here would 403 (the reported regression).
    # Both approval paths must move together when T_rbac replaces the stub.
    from flowgate.flow.workflow.pipeline.routes import (
        _get_user_permissions as _resolve_user_permissions,
    )

    locale = request.headers.get("x-locale") or "ko"
    approver_perms = _resolve_user_permissions(current_user)
    requested_type = (body.type_code or "").strip().upper()
    if requested_type not in {"N", "T", "T2"}:
        raise HTTPException(
            status_code=422,
            detail=f"Auto-approved document not allowed for type: {requested_type}",
        )
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_type(requested_type):
        # F99-5: a new T2 instruction would open a TR2 apply proposal; TR2 is retired.
        raise HTTPException(status_code=retirement.http_status(), detail=retirement.payload("next_document"))
    prev_doc = document_service.get_document(body.prev_doc_id)
    if prev_doc is None:
        raise HTTPException(status_code=404, detail=f"Previous document not found: {body.prev_doc_id}")
    if prev_doc.get("group_id") != body.group_id:
        raise HTTPException(status_code=422, detail="group_id does not match the previous document.")
    _reject_if_group_ai_running(prev_doc)
    try:
        return create_next_approved_core(
            project_id=body.project_id,
            group_id=body.group_id,
            # v02gui.0012: the group's permanent module key wins over the request's module.
            module=_canonical_doc_module(body.project_id, body.group_id, body.module),
            prev_doc_id=body.prev_doc_id,
            type_code=body.type_code,
            actor_user_id=current_user["user_id"],
            approver_perms=approver_perms,
            locale=locale,
        )
    except NextApprovedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


# ── Final-approval (AC) workflow step — file-less ─────────────────────────────

class _GroupDocRef(BaseModel):
    doc_id: str


class _ReopenBody(BaseModel):
    doc_id: str
    target_seq: int


class _RestoreBody(BaseModel):
    doc_id: str
    destination_seq: Optional[int] = None


# the return-point helpers this router used to define itself
# — _record_return_point / _return_point_payload / _group_workflow_root_doc, plus the
# fingerprint pair they leaned on — were byte-for-byte copies of the ones in
# services/workflow_rework_service.py. Two copies meant a rewind fix could land in one and
# miss the other; the actual HTTP reopen already delegated to the service
# (reopen_to_target), so the router's copies were the ones drifting out of use. They are gone:
# the service owns the contract and this module calls it.
from flowgate.flow.workflow.decision.rework import (  # noqa: E402
    content_fingerprint as _content_fingerprint,
    group_workflow_root_doc as _group_workflow_root_doc,
    return_point_payload as _return_point_payload,
)


@router.post("/workflow/final-approval", status_code=201)
@require_permission("project.document.create")
def open_final_approval(
    body: _GroupDocRef,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create the file-less AC (final-approval) document for a group.

    AC is an explicit workflow step, not an artifact: a documents row is created
    (so it gets a tab / header / action bar like any doc) but no .md file is
    written. Allowed only when the computed workflow head is AC (every step doc
    approved). Idempotent — reuses an existing un-approved AC.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    doc = _db_docs.get_by_id(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    module = doc.get("module") or "none"
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")

    APPROVED = {"approved", "wf_done"}
    group_docs = _db_docs.list_documents(project_id=project_id, group_id=group_id, limit=200)
    existing = [
        c for c in group_docs
        if c.get("type_code") == "AC"
        and c.get("status") != "archived"
        and c.get("doc_review_status") not in APPROVED
    ]
    if existing:
        return {"data": existing[0], "doc_id": existing[0]["doc_id"]}

    # Guard: the final-approval step is reachable only when the head is AC.
    if _parse_doc_workflow(doc).get("workflow_head_type") != "AC":
        raise HTTPException(status_code=409, detail="Final approval is not the current step")

    root_doc = _group_workflow_root_doc(doc)
    try:
        # AC is an ephemeral, always-terminal, file-less doc that reopen deletes
        # and recreates. Using reserve_document would burn a permanent group
        # number on every reopen→reapprove cycle (0004 → 0006). Derive it from
        # MAX(seq)+1 without consuming the shared counter so the number stays
        # stable (always the slot right after the last real doc).
        doc_code = numbering_service.peek_document_code(
            group_id=group_id, doc_type="AC", module=module,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    new_id = f"{group_id}.{doc_code}"

    data: dict[str, Any] = {
        "doc_id": new_id,
        "project_id": project_id,
        "module": module,
        "group_id": group_id,
        "type_code": "AC",
        "seq": seq_no,
        "title": "Final Approval",
        "status": "draft",
        "target_id": (root_doc or doc).get("doc_id"),
        "owner_id": current_user["user_id"],
        "file_path": None,   # file-less by design
    }
    created = document_service.create_document(data, actor_user_id=current_user["user_id"])
    from flowgate.flow.workflow.pipeline.service import transition_document_review
    transition_document_review(
        doc_id=new_id, action="submit",
        actor_user_id=current_user["user_id"], user_permissions={"document.update"},
    )
    refreshed = _db_docs.get_by_id(new_id)
    return {"data": refreshed or created, "doc_id": new_id}


@router.post("/workflow/reopen")
@require_permission("project.document.update")
def reopen_workflow(
    body: _ReopenBody,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Time-machine reopen: roll the workflow back to an earlier step.

    Every workflow-step doc with seq >= target_seq has its approval revoked
    (reset to pending_review); the file-less AC doc is deleted; the R doc
    returns to wf_in_progress. Documents are preserved — only approvals roll
    back — so the worker revises and re-submits.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    doc = _db_docs.get_by_id(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    graph_refusal = _graph_contact.time_machine_refusal(doc, request)
    if graph_refusal is not None:
        return graph_refusal
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")

    from flowgate.workspace.document.core.mutation_policy import human_principal
    from flowgate.flow.workflow.decision.rework import reopen_to_target

    return reopen_to_target(
        doc_id=body.doc_id,
        target_seq=body.target_seq,
        actor=current_user,
        mutation_context=human_principal(current_user),
    )


@router.get("/workflow/{doc_id}/return-point")
@require_permission("project.document.read")
def get_workflow_return_point(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    from flowgate.workspace.document.repository import documents as _db_docs

    doc = _db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    group_id = doc.get("group_id")
    if not group_id:
        raise HTTPException(status_code=400, detail="Document has no group")
    payload = {"ok": True, "return_point": _return_point_payload(group_id)}
    # the rewind dialog opens on this call, so the commit preview rides
    # along instead of getting an endpoint of its own (one group, one answer). It is
    # additive and optional: if it cannot be assembled the key is simply absent, the
    # dialog shows "확인할 수 없음" per step and the confirm button stays enabled —
    # git state has never been allowed to block a rewind.
    try:
        from flowgate.delivery.report.commit import commit as _tr_commit
        payload["tr_commit_preview"] = _tr_commit.commit_preview(group_id)
    except Exception:
        _log.warning("tr commit preview failed for %s", group_id, exc_info=True)
    return payload


@router.post("/workflow/{doc_id}/return-point/cancel-commits")
@require_permission("project.document.update")
def retry_cancel_tr_commits(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Re-run ONLY the TR commit cancel for this document's group (0332 P0006 §4).

    What the [다시 시도] button on the rewind result screen calls. The rewind itself is
    long committed, so this touches no document — it re-walks the return point's still
    un-approved steps and tries their commits again. Guarded by ``document.update``
    like reopen (this is the tail of a rewind, not a new approval), and behind the same
    disposed/AI-running gates so a retry cannot slip into a group those close.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.delivery.report.commit import commit as _tr_commit

    doc = _db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    try:
        result = _tr_commit.cancel_retry(group_id)
    except Exception:
        # Same rule as the rewind: an unexpected failure here reports "nothing was
        # attempted", it does not turn a read-and-retry button into a 500.
        _log.warning("tr commit cancel retry failed for %s", group_id, exc_info=True)
        result = _tr_commit.empty_cancel_result()
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return {"ok": True, "tr_commit_cancel": result}


@router.post("/workflow/{doc_id}/return-point/reapply-commits")
@require_permission("project.document.update")
def retry_reapply_tr_commits(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Re-run ONLY the source restore for this document's group (0332 T0018 §3-5).

    The mirror of :func:`retry_cancel_tr_commits`, and deliberately its twin down to the
    guards: the same ``document.update`` permission, the same disposed / AI-running gates,
    and the same rule that an unexpected failure reports "nothing was attempted" instead of
    turning a retry button into a 500. Touches no document — the forward restore that
    re-approved them is long committed; this only puts the source back.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.delivery.report.commit import commit as _tr_commit

    doc = _db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    try:
        result = _tr_commit.reapply_retry(group_id)
    except Exception:
        _log.warning("tr commit reapply retry failed for %s", group_id, exc_info=True)
        result = _tr_commit.empty_restore_result()
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return {"ok": True, "tr_commit_restore": result}


# K11 — the forward restore's audit trail, a SEPARATE event for the same reason
# `workflow_rework_service.EVT_TR_COMMIT_CANCEL` is one: the restore's own event row is
# written inside the transaction, before git has run, and backfilling a committed audit row
# is the history edit this whole group refuses to do.
EVT_TR_COMMIT_REAPPLY = "workflow_restore_tr_commit_reapply"


def _attach_tr_commit_restore(
    payload: dict, project_id: str, group_id: str, restored: list[str], actor_user_id: str
) -> None:
    """Put the restored steps' source back and hang the outcome on the response.

    Whole key or no key — the rule ``_rearm_git`` already applies to ``tr_commit_cancel``.
    A half-filled object would have the screen announce that the source came back from a
    call that never ran, and "the restore is final either way" (D0005 K8) only stays true
    if the response never overstates what git did.
    """
    from flowgate.delivery.report.commit import commit as _tr_commit
    from flowgate.flow.workflow.pipeline import event_logger as _event_logger

    try:
        result = _tr_commit.restore_for_return(group_id, restored)
    except Exception:
        _log.warning("tr commit reapply failed for %s", group_id, exc_info=True)
        return
    payload["tr_commit_restore"] = result

    if not actor_user_id:
        return
    if not (result.get("blocked_reason") or result.get("reapplied") or result.get("skipped")):
        # A restore of a group that never had a canceled commit writes nothing: an audit
        # row saying "nothing happened" on every restore buries the ones that mean something.
        return
    try:
        _event_logger.log_event(
            event_type=EVT_TR_COMMIT_REAPPLY,
            project_id=project_id,
            actor_user_id=actor_user_id,
            group_id=group_id,
            metadata=dict(result),
        )
    except Exception:  # pragma: no cover - audit stays best-effort
        _log.warning("tr commit reapply audit failed for %s", group_id, exc_info=True)


@router.post("/workflow/restore")
@require_permission("project.document.update")
def restore_workflow(
    body: _RestoreBody,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Reverse time-machine restore: re-approve unchanged rollback steps."""
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.flow.workflow.repository import workflow_return_points as _db_rp
    from flowgate.infra.db.connection import get_store
    from flowgate.flow.workflow.pipeline import event_logger as _event_logger

    doc = _db_docs.get_by_id(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    graph_refusal = _graph_contact.time_machine_refusal(doc, request)
    if graph_refusal is not None:
        return graph_refusal
    group_id = doc.get("group_id")
    project_id = doc.get("project_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)

    with get_store().transaction():
        rp = _db_rp.get_by_group(group_id)
        root_doc = _group_workflow_root_doc(doc)
        root_status = (root_doc or doc).get("doc_review_status") or "wf_in_progress"
        if rp is None:
            return {
                "ok": True,
                "restored": [],
                "stopped_at": None,
                "stopped_doc_id": None,
                "reached_front": False,
                "root_status": root_status,
                "return_point_cleared": False,
            }

        front_seq = int(rp["front_seq"])
        current_min = _db_rp.current_pending_min_seq(rp["id"])
        lower_bound = current_min if current_min is not None else front_seq
        destination = body.destination_seq if body.destination_seq is not None else front_seq
        destination = max(lower_bound, min(int(destination), front_seq))

        restored: list[str] = []
        stopped_at: int | None = None
        stopped_doc_id: str | None = None
        for candidate in _db_rp.list_candidates(rp["id"], destination):
            fingerprint = _content_fingerprint(candidate)
            if fingerprint is None or fingerprint != candidate.get("fingerprint"):
                stopped_at = int(candidate.get("seq") or 0)
                stopped_doc_id = candidate.get("doc_id")
                break
            restore_status = candidate.get("prev_status") or "approved"
            _db_docs.update(candidate["doc_id"], {"doc_review_status": restore_status})
            restored.append(candidate["doc_id"])

        reached_front = stopped_at is None and destination == front_seq
        return_point_cleared = False
        if reached_front:
            # Finalize (restore the root's pre-rewind status, clear the return point) ONLY when the
            # restore actually reconstructed the approved baseline. If any snapshot doc is still
            # pending_review — a pre-existing polluted return point whose prev_status was itself
            # pending — keep the return point and leave the root untouched rather than finalizing over
            # a pending step and laundering the pollution on the next rewind.
            still_pending = _db_rp.current_pending_min_seq(rp["id"])
            if still_pending is None:
                # Honest re-declaration: walk the root back to whatever it held before the rewind.
                # A genuinely-completed workflow becomes wf_done again; a workflow rewound mid-flight
                # is restored to wf_in_progress instead of being falsely declared done (0158). Legacy
                # return points predating root_prev_status default to wf_done (their old behaviour).
                target_root_status = rp.get("root_prev_status") or "wf_done"
                if root_doc is not None and root_doc.get("doc_review_status") != target_root_status:
                    _db_docs.update(root_doc["doc_id"], {"doc_review_status": target_root_status})
                    root_doc = _db_docs.get_by_id(root_doc["doc_id"])
                _db_rp.delete(rp["id"])
                return_point_cleared = True

        final_root = root_doc or _group_workflow_root_doc(doc) or doc
        root_status = final_root.get("doc_review_status") or root_status
        try:
            _event_logger.log_event(
                event_type="reverse_time_machine",
                project_id=project_id,
                actor_user_id=current_user["user_id"],
                group_id=group_id,
                document_id=final_root.get("id"),
                metadata={
                    "restored": restored,
                    "stopped_at": stopped_at,
                    "destination_seq": destination,
                    "front_seq": front_seq,
                    "return_point_cleared": return_point_cleared,
                },
            )
        except Exception as exc:  # pragma: no cover - best-effort event trail
            _log.warning("[workflow restore] event logging failed: %s", exc, exc_info=True)

        payload: dict[str, Any] = {
            "ok": True,
            "restored": restored,
            "stopped_at": stopped_at,
            "stopped_doc_id": stopped_doc_id,
            "reached_front": reached_front,
            "root_status": root_status,
            "return_point_cleared": return_point_cleared,
        }

    # K11 — the source half, and deliberately OUTSIDE the transaction above.
    # git is slow and takes the project lock; the rewind direction already learned to split
    # (`reopen_to_target` closes its transaction, then calls `_rearm_git`) and this is the
    # same shape read the other way. Only the steps this call actually brought forward are
    # in scope, and every existing key above keeps its name and meaning — a restore that
    # predates this feature reads identically.
    if restored:
        _attach_tr_commit_restore(
            payload, project_id, group_id, restored, current_user["user_id"],
        )
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return payload


def _create_next_empty_document_for_auto_draft(
    *,
    project_id: str,
    group_id: str,
    r_doc_id: str,
    type_code: str,
    title: str,
    module: str = "none",
    actor_user_id: str,
) -> dict | None:
    """AUTO_RESULT_DRAFT automatic draft creation — thin wrapper callable without HTTP context.

    T605 design choice A: compliant with NR143 §0 / DB004 §6.2.
    Called from pipeline_service._on_approval_advance_sequence() to auto-create
    N→NR and T→TR drafts after transition_document_review approval.

    Returns the created doc dict, or None if not applicable / failed.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.flow.workflow.pipeline.service import (
        register_workflow_result,
        transition_document_review,
    )

    seq = _db_wfseq.get_sequence_by_doc_id(r_doc_id)
    if seq is None:
        return None

    head = _db_wfseq.get_effective_head(seq["id"])
    if head is None:
        return None

    head_type = str(head.get("type") or "").upper()
    if head_type != type_code:
        return None  # next slot type differs from the requested type

    result_doc_id = head.get("result_doc_id")
    if result_doc_id is not None:
        return None  # slot already has a result doc — not pending

    try:
        doc_code = numbering_service.reserve_document(
            group_id=group_id,
            doc_type=type_code,
            module=module,
        )
    except ValueError:
        return None

    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    doc_id = f"{group_id}.{doc_code}"
    next_type = _next_workflow_type(seq["id"], head["id"])
    doc_file_path = storage_paths.document_path(
        project_id=project_id,
        group_code=group_id,
        doc_code=doc_code,
        filename="document.md",
        module=module,
        branch=_get_project_branch(project_id),
    )
    md_content = _build_next_empty_content(
        project_id=project_id,
        module=module,
        group_id=group_id,
        type_code=type_code,
        doc_code=doc_code,
        title=title,
        target_id=r_doc_id,
        next_type=next_type,
    )

    try:
        doc_file_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
    except OSError:
        return None

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": project_id,
        "module": module,
        "group_id": group_id,
        "type_code": type_code,
        "seq": seq_no,
        "title": title,
        "status": "draft",
        "target_id": r_doc_id,
        "triggered_by": r_doc_id,
        "owner_id": actor_user_id,
        "file_path": storage_paths.to_storage_relative(doc_file_path, project_id),
    }

    created_doc: dict | None = None
    try:
        store = get_store()
        with store.transaction():
            created_doc = document_service.create_document(data, actor_user_id=actor_user_id)
            register_workflow_result(
                item_id=head["id"],
                registered_path=storage_paths.to_storage_relative(
                    doc_file_path, project_id
                ),
                registered_doc_id=created_doc["doc_id"],
                registered_at=now_iso(),
                actor_user_id=actor_user_id,
            )
            transition_document_review(
                doc_id=created_doc["doc_id"],
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
            )
            from flowgate.workspace.document.repository import documents as _db_docs
            refreshed = _db_docs.get_by_id(created_doc["doc_id"])
            if refreshed is not None:
                created_doc = refreshed
    except Exception:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
        except OSError:
            pass
        return None

    return created_doc



@router.get("")
@require_permission("project.document.read")
def list_documents(
    project_id: str = Query(...),
    module: Optional[str] = Query(None),
    group_id: Optional[str] = Query(None),
    type_code: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
) -> list[dict]:
    """Fetch the list of documents."""
    return document_service.list_documents(
        project_id=project_id,
        module=module,
        group_id=group_id,
        type_code=type_code,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get("/detail")
@require_permission("project.document.read")
def get_document_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch a single document (RPC style — query param)."""
    return get_document(doc_id, include=None, current_user=current_user)


@router.get("/content")
@require_permission("project.document.read")
def get_document_content_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch document content (RPC style — query param)."""
    return get_document_content(doc_id, current_user)


@router.get("/body-diagnosis")
@require_permission("project.document.read")
def diagnose_document_bodies(
    group_id: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Read-only body diagnosis of a Flow or a project (0064 T-B1d, L0005 2.11, P0006 §2.6).

    Every unreadable document with its reason, the recommended recovery method and what recovering it may
    lose. Nothing is written: no row, no file, no ``id_counter``. A static path, so it is registered before
    ``/{doc_id}``.
    """
    from flowgate.workspace.document.core import body_recovery
    from flowgate.account.identity.rbac import access

    # The decorator above cannot see a project for an unknown group, so the scope
    # is resolved here with the same normalised IDs the diagnosis reads, and the
    # diagnosis runs only once that stored project passes the member check.
    group_id = access.normalize_id(group_id) or None
    project_id = access.normalize_id(project_id) or None
    if (group_id is None) != (project_id is None) and not access.is_admin(current_user):
        scope_project = access.project_of_group(group_id) if group_id is not None else project_id
        if scope_project is None:
            raise HTTPException(status_code=404, detail=f"Flow not found: {group_id}")
        access.require(current_user, scope_project, "project.document.read")
    return body_recovery.diagnose_scope(group_id=group_id, project_id=project_id)


@router.post("/body-recovery")
@require_permission("project.document.update")
def recover_document_bodies(
    body: BodyRecoveryRequest,
    current_user: dict = Depends(get_current_user),
):
    """Recover the selected documents one transaction each (0064 T-B1d, L0005 2.13, P0006 §2.8).

    Each document is judged exactly as ``regenerate`` judges it; a refusal or a failure is that document's
    result and the next one goes on. A well-formed request always answers 200.
    """
    from flowgate.workspace.document.core import body_recovery

    if not 1 <= len(body.selections) <= body_recovery.BULK_RECOVERY_MAX:
        return JSONResponse(status_code=422, content={
            "detail": body_recovery.SELECTION_COUNT_INVALID, "error": "selection_count_invalid"})
    if any(s.expected_method is not None and s.expected_method not in body_recovery.METHODS
           for s in body.selections):
        raise HTTPException(status_code=422, detail=body_recovery.UNKNOWN_METHOD)
    return body_recovery.recover_bulk([(s.doc_id, s.expected_method) for s in body.selections],
                                      current_user["user_id"])


@router.post("/mention-copy")
@require_permission("project.document.read")
def record_mention_copy(
    body: MentionCopyRecordRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Record that the current user copied this document's mention block (R0001 / NR0003 rev4).

    Persists per-(user, doc) state so the header badge survives reloads/tabs/devices. A fresh
    copy overwrites the previous (UPSERT) — only the last copied mention is shown. Read-scope
    permission is sufficient: this records the caller's own state, not a document mutation.
    """
    row = db_mention_copies.upsert(current_user["user_id"], body.doc_id, body.mention_kind)
    return {"ok": True, "mention_kind": row["mention_kind"], "copied_at": row["copied_at"]}


@router.get("/mention-copy")
@require_permission("project.document.read")
def get_mention_copy(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Return the current user's last copied-mention state for a document (badge hydration).

    `copied: false` means the user has not copied this document's mention — the header renders
    no badge (NR0003 rev4: there is no 'before copy' state, absence == not copied).
    """
    row = db_mention_copies.get(current_user["user_id"], doc_id)
    if not row:
        return {"ok": True, "copied": False}
    return {
        "ok": True,
        "copied": True,
        "mention_kind": row["mention_kind"],
        "copied_at": row["copied_at"],
    }


@router.post("/import-url")
@require_permission("project.document.update")
def import_document_url(
    body: DocumentUrlImportRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    doc = document_service.get_document(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    final_approved = document_service.is_final_approved(doc)
    if not document_service.is_document_editable(doc, final_approved=final_approved):
        if final_approved:
            detail = "Modification not allowed after final approval."
        else:
            detail = f"Modification not allowed for status: {doc.get('status')}"
        raise HTTPException(status_code=422, detail=detail)
    try:
        data = url_import_service.fetch_text(body.url)
    except url_import_service.UrlImportError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    return {"data": data}


@router.patch("/content")
@require_permission("project.document.update")
def update_document_content_rpc(
    body: DocumentContentUpdateRpc,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save document content (RPC style — body)."""
    return update_document_content(
        body.doc_id,
        DocumentContentUpdate(content=body.content),
        current_user,
        request,
    )


class TestBriefSaveBody(BaseModel):
    text: str = Field(max_length=20000)
    expected_content: str


@router.get("/{doc_id}/test-brief")
@require_permission("project.document.read")
def get_test_brief(doc_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.delivery.verify.runs import spec as test_spec_service
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if str(doc.get("type_code") or "").upper() != "TS":
        raise HTTPException(status_code=422, detail={"error": "not_ts"})
    content = test_run_service._read_doc_content_or_empty(doc)
    return {"text": test_spec_service.brief_parts(content)[1], "content": content}


@router.put("/{doc_id}/test-brief")
@require_permission("project.document.update")
def save_test_brief(doc_id: str, body: TestBriefSaveBody,
                    current_user: dict = Depends(get_current_user), request: Request = None) -> dict:
    from flowgate.delivery.verify.runs import spec as test_spec_service
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    from flowgate.flow.graph.ports.card_document_ports import write_gate
    write_gate("none", doc)
    current = get_test_brief(doc_id, current_user)
    if current["content"] != body.expected_content:
        raise HTTPException(status_code=409, detail={"error": "content_conflict"})
    content = test_spec_service.replace_brief(current["content"], body.text)
    saved = update_document_content(doc_id, DocumentContentUpdate(content=content), current_user, request)
    if isinstance(saved, JSONResponse):
        return saved
    return {**saved, "text": test_spec_service.brief_parts(content)[1], "content": content}


class TestSpecSaveBody(BaseModel):
    """Structured TS editor payload (0549 T0008). ``cases`` items use the canonical keys of
    test_spec_service.SPEC_FIELDS plus case_id/title."""

    cases: list[dict] = Field(default_factory=list)
    title: Optional[str] = None
    intro: Optional[str] = None
    locale: Optional[str] = None


@router.get("/{doc_id}/test-document")
@require_permission("project.document.read")
def get_test_document(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Structured TS specification / TSR test report for the document body (0549 T0008).

    ``contract_version`` 1 (or a TSR assembled from a legacy run) tells the client to keep
    rendering the Markdown body; 2 carries the parsed cases / the report record.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.verify.runs import service as _test_run_service
    from flowgate.delivery.verify.runs import spec as _test_spec_service

    out = _test_run_service.describe_test_document(doc)
    if out.get("kind") == "TS" and out.get("contract_version") == _test_spec_service.CONTRACT_LEGACY:
        # An empty/new TS may START as a specification; a TS that already carries legacy
        # executable cases is never re-interpreted.
        try:
            _test_run_service.parse_test_cases(_test_run_service._read_doc_content_or_empty(doc))
            out["can_start_spec"] = False
        except _test_run_service.TestCaseParseError:
            out["can_start_spec"] = True
    return {"ok": True, **out}


@router.put("/{doc_id}/test-spec")
@require_permission("project.document.update")
def save_test_spec(
    doc_id: str,
    body: TestSpecSaveBody,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save the structured TS editor through the ordinary content save (0549 T0008).

    The canonical document body stays Markdown: the cases are rendered into the
    specification grammar, the existing frontmatter is kept with ``test_contract_version:
    2`` asserted, and the result is written by ``update_document_content`` — so revision,
    review, audit and export keep working on the same file as before. Invalid cases are
    refused with every validation error at once (422), nothing is written.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.flow.graph.ports.card_document_ports import write_gate
    write_gate("none", doc)
    if str(doc.get("type_code") or "").upper() != "TS":
        raise HTTPException(status_code=422, detail={"error": "not_ts", "doc_id": doc_id})
    from flowgate.delivery.verify.runs import service as _test_run_service
    from flowgate.delivery.verify.runs import spec as _test_spec_service

    current = _test_run_service._read_doc_content_or_empty(doc)
    contract = _test_spec_service.detect_contract_version(current)
    if contract == _test_spec_service.CONTRACT_LEGACY:
        try:
            _test_run_service.parse_test_cases(current)
            raise HTTPException(status_code=409, detail={
                "error": "legacy_executable_ts",
                "message": "This TS holds legacy executable cases; it is not re-interpreted "
                           "as a specification.",
            })
        except _test_run_service.TestCaseParseError:
            pass
    cases, errors = _test_spec_service.validate_cases_payload(body.cases)
    if not errors:
        errors = _test_spec_service.unrunnable_case_errors(
            cases, _test_spec_service.parse_spec(current)["cases"])
    if errors:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_spec", "errors": errors,
            "message": "; ".join(err["message"] for err in errors[:10]),
        })
    _fields, block, _body = _test_spec_service.split_frontmatter(current)
    locale = body.locale if body.locale in ("ko", "en", "ja") else "ko"
    if body.locale is None:
        # Structured callers need not know the document's language. Match the same
        # first recognized H2 that the specification parser reads.
        headings = dict(zip(_test_spec_service.SPEC_SECTION_NAMES, ("ko", "en", "ja")))
        for line in _body.splitlines():
            heading = line.strip()
            if heading.startswith("## ") and heading[3:] in headings:
                locale = headings[heading[3:]]
                break
    content = _test_spec_service.replace_spec_cases(
        current, cases, title=(body.title or doc.get("title") or doc_id).strip(), locale=locale,
    )
    if body.intro is not None:
        content = _test_spec_service.replace_brief(content, body.intro)
    saved = update_document_content(
        doc_id, DocumentContentUpdate(content=content), current_user, request
    )
    if isinstance(saved, JSONResponse):
        return saved
    return {**saved, "ok": True, "cases": cases}


@router.patch("/workflow")
@require_permission("project.document.update")
def update_document_workflow_rpc(
    body: WorkflowUpdateRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Save finalized workflow steps (RPC style — body)."""
    return update_document_workflow(
        body.doc_id,
        WorkflowUpdate(workflow_steps=body.workflow_steps),
        current_user,
    )


@router.patch("/update")
@require_permission("project.document.update")
def update_document_rpc(
    body: DocumentUpdateRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Update document fields (RPC style — body)."""
    return update_document(
        body.doc_id,
        DocumentUpdate(**body.model_dump(exclude={"doc_id"})),
        current_user,
    )


@router.delete("/delete", status_code=204, response_model=None)
@require_permission("project.document.delete")
def delete_document_rpc(
    body: DocumentDeleteRpc,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document (RPC style — body)."""
    return delete_document(body.doc_id, current_user)


@router.post("/transitions")
@require_permission("project.document.update")
def transition_document_rpc(
    body: TransitionRequestRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Perform document state transition (RPC style — body)."""
    return transition_document(
        body.doc_id,
        TransitionRequest(to_state=body.to_state, reason=body.reason),
        current_user,
    )


async def _attachment_permission_refusal(doc_id: str, user: Optional[dict], permission: str):
    """flowgate.chat.0017 CH0002 (decision 3 at seq 11): the attachment routes' project permission.

    The ``@require_permission`` decorators in this router resolve to the no-op stub (there is no
    top-level ``rbac`` package, see ``# ── RBAC stub``), and the attachment routes carried none
    at all, so any logged-in user could list, download, upload or delete the attachments of a
    document in a project they hold no role in. These routes now check the same per-project
    permission through the shared judgment ``rbac.access.can`` on the document's stored
    project (administrators pass, everyone else must be a member of that project; a role on
    ``__SYSTEM__`` alone is not membership): ``project.document.read`` to see,
    ``project.document.update`` to change. A missing document is left to the service, which
    answers its own 404.
    """
    import anyio.to_thread

    def judge():
        from flowgate.workspace.document.repository import documents as _db_docs
        from flowgate.account.identity.rbac import access

        doc = _db_docs.get_by_id(doc_id)
        if doc is None:
            return None
        if access.can(user, doc.get("project_id"), permission):
            return None
        return attachments.AttachmentError(
            403, "FORBIDDEN", "You do not have permission for this document's attachments.",
            doc_id=doc_id, permission=permission,
        ).response()

    return await anyio.to_thread.run_sync(judge)


@router.post("/attachments", status_code=201)
async def upload_attachment_rpc(
    request: Request,
    doc_id: str = Form(...),
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Attach a file to a document (RPC style — form field doc_id).

    Compatibility wrapper kept alive for the existing header upload modal (P0011 §1-1). Two
    things changed in flowgate.default.0060 T0016 §3-3:

    * It no longer calls the REST *route function*. NR0015 §2-3 measured that coupling and
      required it be cut — the RPC turns its single part into a one-element list and calls
      the same shared upload service the REST route calls, so the two entry points cannot
      drift apart (D0010 §6-6).
    * The response `path` is storage-relative, not the old absolute `str(dest)` (NR0003 G4 /
      P0011 §9). The response body keeps its flat single-object shape so the modal's
      existing success handling is untouched, and the `Deprecation` / `Link` headers point
      new callers at the canonical URL.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.upload_attachments(
            doc_id, [file], current_user, request.headers.get("content-length")
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:upload_rpc", doc_id=doc_id).response()

    items = data.get("attachments") or []
    return JSONResponse(
        status_code=201,
        content={"data": items[0] if items else {}},
        headers={
            "Deprecation": "true",
            "Link": f'</api/v1/documents/{doc_id}/attachments>; rel="successor-version"',
        },
    )


def _shape_review(row: dict) -> dict:
    """Convert a document_reviews row for the frontend, parsing findings JSON and deriving its count."""
    from flowgate.workspace.document.repository import document_reviews as _db_reviews_shape

    raw = row.get("findings")
    findings: list = []
    if isinstance(raw, str):
        try:
            parsed = _json.loads(raw)
            if isinstance(parsed, list):
                findings = parsed
        except (ValueError, TypeError):
            findings = []
    elif isinstance(raw, list):
        findings = raw
    # Resolve reviewer_id (raw UUID) → human-readable name for display. The raw UUID is
    # meaningless in the UI; fall back to None so the client shows a generic label.
    reviewer_id = row.get("reviewer_id")
    reviewer_name = None
    if reviewer_id:
        try:
            from flowgate.account.identity.repository import users as _db_users
            u = _db_users.get_by_id(reviewer_id)
            if u:
                reviewer_name = u.get("username") or u.get("display_name")
        except Exception:
            reviewer_name = None
    return {
        "id": row.get("id"),
        "revision_no": row.get("revision_no"),
        "reviewer_id": reviewer_id,
        "reviewer_name": reviewer_name,
        # one shared builder for both read surfaces, so the key set and
        # the true/false/null normalization of fallback_used cannot drift apart.
        "review_provider": _db_reviews_shape.review_provider_payload(row),
        "actor": _db_reviews_shape.review_actor(row),   # (T-1)
        "review_intent": row.get("review_intent"),
        "superseded_review_id": row.get("superseded_review_id"),
        "verdict": row.get("verdict"),
        "finding_count": len(findings),  # Computed by the server, not the AI.
        "findings": findings,
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
        "created_at": row.get("created_at"),
    }


def _load_ai_reviews(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    """Return the latest review and newest-first history, or (None, []) when no reviews exist."""
    from flowgate.workspace.document.repository import document_reviews as _db_reviews
    try:
        rows = _db_reviews.list_by_doc(doc_id)
    except Exception:
        return None, []
    shaped = [_shape_review(r) for r in rows]
    return (shaped[0] if shaped else None), shaped


def _load_group_test_run(doc: dict) -> dict:
    """0441 TR0005 rev2: "a test is running somewhere in this group" for the action bar.

    0441 TR0005 rev10: on failure this reports ``active=None`` (unconfirmed), not ``False``
    (confirmed idle) — see the matching note on ``test_run_service.load_group_test_run``,
    whose own internal except already answers the same way. This except only remains as a
    second, independent fail-closed layer (e.g. if the import itself ever failed) and must
    not contradict it.
    """
    try:
        from flowgate.delivery.verify.runs import service as _test_run_service

        return _test_run_service.load_group_test_run(doc.get("group_id"))
    except Exception:  # noqa: BLE001 - display-only extra must not break document lookup
        return {"active": None, "run_id": None, "doc_id": None, "status": None}


def _load_test_runs(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        from flowgate.delivery.verify.runs import service as _test_run_service

        return _test_run_service.load_test_run_embed(doc_id)
    except Exception:
        return None, []


def _scope_fallback_body(doc: dict) -> Optional[str]:
    """Body read used only when building an unevaluated verdict (0390 TR0005 rev2).

    A document's body lives in a file, not in the documents row (there is no `doc['content']`),
    so it is read directly here. The caller orders things so this runs only for a checked type
    with no stored verdict, and this function itself never opens the file for a non-target
    type — document detail is hit on every tab open and every SSE refresh, so this avoids
    adding one more disk read to every document.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    if str(doc.get("type_code") or "").upper() not in tool_registry.MUTATING_STEP_TYPES:
        return None
    try:
        path = _document_file_path(doc)
    except HTTPException:
        return None
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


@router.get("/{doc_id}")
@require_permission("project.document.read")
def get_document(
    doc_id: str,
    include: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch a single document.

    0064 T#4 (P0006 §3.1): ``converted_from`` / ``converted_to`` / ``live_root_doc_id`` are added, and with
    ``include=root_conversion`` the R↔B conversion judgement for the other root type (a pure read). Without the
    query the judgement is not computed.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    out = _parse_doc_workflow(doc)
    from flowgate.workspace.document.core.roots import conversion as _root_conversion

    out.update(_root_conversion.document_conversion_items(doc))
    if "root_conversion" in {part.strip() for part in (include or "").split(",")}:
        try:
            out["root_conversion"] = _root_conversion.preview_root_conversion(doc)
        except Exception:  # noqa: BLE001 — no guessed judgement: the screen falls back to the server's answer
            _log.warning("root conversion preview failed: %s", doc_id, exc_info=True)
            out["root_conversion"] = None
    try:
        out["download_available"] = bool(doc.get("file_path")) and _document_file_path(doc).is_file()
    except (HTTPException, OSError, ValueError):
        out["download_available"] = False
    # AI review results (document_reviews child records), variant C: latest review plus full history.
    out["ai_review"], out["ai_review_history"] = _load_ai_reviews(doc_id)
    out["test_run"], out["test_run_history"] = _load_test_runs(doc_id)
    # Group-scoped, NOT document-scoped: every document of the group gets the same answer,
    # so the action bar of a sibling tab can lock itself while a run is in flight elsewhere.
    out["group_test_run"] = _load_group_test_run(doc)
    # the test controls need the TS contract before any result exists (a
    # specification TS is never run by the server, so its [run] button must not appear), and
    # the TSR action bar needs the server-computed gate (a report that did not pass the gate
    # cannot be approved). Both are display-only extras: a failure omits them.
    try:
        type_code = str(doc.get("type_code") or "").upper()
        if type_code in ("TS", "TSR"):
            from flowgate.delivery.verify.runs import service as _test_run_service

            if type_code == "TS":
                out["test_contract_version"] = _test_run_service.ts_contract_version(doc)
            else:
                out["test_gate"] = _test_run_service.tsr_gate_state(doc, memo=True)
    except Exception:  # noqa: BLE001 — display-only extras must not break document lookup
        pass
    # TR work-scope check result. It lives in meta, but is unfolded here so the
    # screen never parses the meta string itself. the earlier implementation: with no stored verdict, if
    # the type is checked and the body has a changed-files section, an unevaluated verdict
    # carrying only the declared list read from the body is shipped instead — to remove the
    # symptom where the sidebar's work-scope card vanished entirely on a document submitted
    # before its type became checked (say). With neither, the key is omitted as before.
    try:
        from flowgate.delivery.report.commit import scope as _tr_scope

        verdict = _tr_scope.verdict_from_meta(doc.get("meta"))
        if verdict is None:
            verdict = _tr_scope.unevaluated_verdict(
                doc.get("type_code"), _scope_fallback_body(doc)
            )
        if verdict is not None:
            out["tr_scope"] = verdict
    except Exception:  # noqa: BLE001 — display-only extras must not break document lookup
        pass
    return out


def _conversation_compat_block(doc_id: str, projection: bool) -> dict:
    """P0003 scenario 15 compatibility summary for an old link into a CH document.

    ``projection`` is repeated inside this block (as well as at the response's top
    level) because both a legacy client reading the flat field and one reading the
    nested summary must be able to tell "this content did not come from the file."
    """
    return {
        "is_conversation": True,
        "head_seq": conv_turn_store.current_head_seq(doc_id),
        "total_turns": conv_turn_store.count_turns(doc_id),
        "participants": len(conv_turn_store.list_participants(doc_id)),
        "turns_url": f"/api/v1/documents/{doc_id}/conversation/turns",
        "projection": projection,
    }


@router.get("/{doc_id}/content")
@require_permission("project.document.read")
def get_document_content(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Return the content of the Markdown file linked to the document.

    A CH document degrades to a compatibility mode (T4 / P0003 scenario 15): once
    migrated, ``content`` is the deterministic render of its current turns (not the
    file, which stops changing the moment migration completes), and the response
    carries a ``conversation`` summary block plus ``projection: true`` so a screen or
    an old bookmark can tell this string is not an editable file body. A LEGACY
    (migration ``failed``) conversation keeps returning its file verbatim, same as
    before, with ``projection: false``. Every other document type's shape is
    unchanged — this endpoint serves all of them.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

    if (doc.get("type_code") or "").upper() in CONVERSATION_TYPE_CODES:
        state = conversation_query_service._ensure_readable_rows(doc_id)
        if state == "failed":
            file_path = _document_file_path(doc)
            content = file_path.read_text(encoding="utf-8") if file_path.is_file() else ""
            return {
                "content": content,
                "projection": False,
                "conversation": _conversation_compat_block(doc_id, False),
            }
        rendered = conversation_markdown_service.render_markdown(doc_id)
        return {
            "content": rendered["content"],
            "projection": True,
            "conversation": _conversation_compat_block(doc_id, True),
        }

    from flowgate.infra.storage.body import file_body_read_state

    state, content = file_body_read_state(doc)
    if state != "readable":
        return _BodyUnavailable(state).response()
    return {"content": content}


@router.patch("/{doc_id}/content")
@require_permission("project.document.update")
def update_document_content(
    doc_id: str,
    body: DocumentContentUpdate,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save a person's edits to the Markdown file linked to the document.

    This route and its RPC alias edit an existing document; they are not submission
    boundaries. Submission-completeness checks remain in inbox new/edit.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _save_write_checks(doc)

    def save():
        fresh = document_service.get_document(doc_id)
        if fresh is None:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
        _save_write_checks(fresh)
        target = _save_target(fresh)
        existed = target.is_file()
        relative = storage_paths.to_storage_relative(target, fresh.get("project_id"))
        data = body.content.encode("utf-8")
        from flowgate.infra.storage.files import overwrite_file, write_new_file

        def write_file() -> None:
            if existed:
                overwrite_file(target, data)
            else:
                write_new_file(target, data)

        updated = stage_body_save(fresh, relative=relative, size=len(data), actor_user_id=current_user["user_id"],
                                  source="console_save", write_file=write_file, after_guard=contacts)
        return {"data": updated, "content": body.content}

    contacts: list = []
    try:
        saved = _run_body_save_guard(doc, save)
    except _BodyUnavailable as exc:
        return exc.response()
    for contact in contacts:                       # the save's committed contacts, its Flow guard left
        contact()
    return saved


def stage_body_save(doc: dict, *, relative: str, size: int, actor_user_id: str, source: str,
                    write_file=None, canvas_event: bool = True, after_guard: Optional[list] = None) -> dict:
    """The rows of a body save, inside the caller's guard transaction (flowgate.v02.0074 T#4, D0006 §2).

    The document row points at ``relative``; ``write_file`` (when given) puts the bytes there; the save evidence
    (``record_body_saved`` with ``source``) is written in the same transaction and the document refresh is queued
    after the commit, with the Canvas' document event unless ``canvas_event`` is off. The content PATCH above writes
    its file here; the work plan deploy (``flowgate.flow.workplan.deploy``) passes no ``write_file`` because it replaces
    the file itself as the last, restorable step of its own guard, and announces its draft change once.
    """
    from flowgate.flow.graph.ports import card_document_ports
    return card_document_ports.write_gate("stage", doc, lambda: _stage_body_save(doc, relative=relative, size=size, actor_user_id=actor_user_id, source=source, write_file=write_file, canvas_event=canvas_event, after_guard=after_guard), relative=relative)


def _stage_body_save(doc, *, relative, size, actor_user_id, source, write_file, canvas_event, after_guard):
    from flowgate.infra.storage.body import record_body_saved
    from flowgate.infra.db.connection import after_commit

    updated = document_service.update_document(doc["doc_id"], {"file_path": relative}, actor_user_id=actor_user_id)
    if write_file is not None:
        write_file()
    record_body_saved(doc, source=source, file_path=relative, size=size)
    after_commit(lambda: _broadcast_document_refresh(doc))
    if doc.get("group_id"):
        # (L-2 CONTENT_SAVED): a person's instruction stage holding this document judges it
        # after the commit (never raises; no handler: nothing).
        from flowgate.flow.graph.ports import card_settings_ports
        flow_id, doc_id = doc["group_id"], doc["doc_id"]

        def contact() -> None:
            card_settings_ports.instruction_saved(flow_id, doc_id)

        if after_guard is not None:
            # a commit callback still holds the save's Flow guard (its in-process lock is released
            # after the callbacks) and the contact takes that guard to judge the stage — inside, it waited the whole
            # lock timeout and judged nothing (FlowLockTimeout). The committed save hands it to its caller, which runs
            # it once the guard is left; a rolled back save hands nothing.
            after_commit(lambda: after_guard.append(contact))
        else:
            after_commit(contact)
    if canvas_event and doc.get("group_id"):
        from flowgate.flow.graph.canvas.canvas_events import (
            CANVAS_REASON_DOCUMENTS, publish_canvas_changed,
        )
        publish_canvas_changed(project_id=doc.get("project_id"), flow_id=doc["group_id"],
                               reason=CANVAS_REASON_DOCUMENTS, actor_user_id=actor_user_id,
                               origin_client_id=None)
    return updated


def _run_body_save_guard(doc: dict, call):
    from flowgate.flow.graph.canvas.flow_guard import run_in_document_guard
    return run_in_document_guard(doc["doc_id"], call)

def _save_target(doc: dict) -> Path:
    if (doc.get("file_path") or "").strip():
        return _document_file_path(doc)
    from flowgate.workspace.document.core.body_recovery import standard_location

    target = standard_location(doc)
    import os

    if os.path.lexists(target):
        raise HTTPException(status_code=409, detail="file_exists_unrecorded")
    return target


def _save_write_checks(doc: dict) -> None:
    from flowgate.flow.graph.ports import card_document_ports
    card_document_ports.write_gate("none", doc)
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    if str(doc.get("type_code") or "").upper() == "TR2":
        raise HTTPException(
            status_code=409,
            detail="Use the TR2 document endpoint with expected_revision.",
        )
    # follow-up: migrated conversations (CH) do not accept full-body replacements
    # (0432.0003-NR §7-1, 0344.0005-L §2-16). 0344.0008-TR attempted this final step,
    # but it remained unfinished after rejection. Removing only the UI's [편집] entry point still lets
    # old bookmarks and direct calls perform the same action. A migrated conversation's file is an unused
    # shell (get_document_content above returns a projection of turns), so leaving this entry open
    # would return a successful-save response without changing the conversation at all.
    # Unmigrated conversations (pending/in_progress/failed) still use the file as their source of truth and save normally.
    # Keep the session-family HTTPException(detail) envelope — 0344.0004-P §0-5.
    if conversation_turn_service.is_full_body_edit_blocked(doc.get("type_code"), doc["doc_id"]):
        raise HTTPException(
            status_code=409,
            detail=conversation_turn_service.full_body_edit_message(doc["doc_id"]),
        )
    final_approved = document_service.is_final_approved(doc)
    if not document_service.is_document_editable(doc, final_approved=final_approved):
        if final_approved:
            detail = "Modification not allowed after final approval."
        else:
            detail = f"Modification not allowed for status: {doc.get('status')}"
        raise HTTPException(status_code=422, detail=detail)


@router.post("/{doc_id}/regenerate")
@require_permission("project.document.update")
def regenerate_document_file(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
    body: Optional[RegenerateRequest] = Body(None),
):
    """Recover the body of a document whose file cannot be read (R0001; 0064 T-B1d, L0005 2.12, P0006 §2.7).

    This is a *recovery* operation, not a content edit, so it deliberately does NOT
    apply the editable/final-approval gate (NR0003 §5) — a missing file must be
    recoverable regardless of workflow state (R0001 itself is ``closed``). An existing file
    is never clobbered: a readable body answers 409 ``file_exists``, and a file another row
    uses answers 409 ``target_in_use``.

    0064 T-B1d: the method is the body diagnosis's (``body_recovery.diagnose_doc``): relink the
    other root number's file or the standard location's file, the newest revision backup, the
    card document's empty draft, else the metadata stub. Inside the document's guard the checks,
    the body state and the diagnosis are taken again; ``expected_method`` (optional) that no longer
    matches refuses with ``diagnosis_changed``. ``restored_from``, ``body_lost`` and ``content`` keep
    their meaning; ``method``, ``body_loss`` and the file paths are added.
    """
    from flowgate.workspace.document.core import body_recovery

    expected = body.expected_method if isinstance(body, RegenerateRequest) else None
    if expected is not None and expected not in body_recovery.METHODS:
        raise HTTPException(status_code=422, detail=body_recovery.UNKNOWN_METHOD)
    try:
        return body_recovery.recover_one(doc_id, expected, current_user["user_id"])
    except body_recovery.RecoveryRefused as refused:
        return _recovery_refused_response(refused)


def _recovery_refused_response(refused) -> JSONResponse:
    """P0006 §2.7: the existing envelopes stay — 404, the disposal 409, the AI run 423 and the TR2 409
    without ``error``; the new refusals are a flat 409 ``{detail, error, evidence | diagnosis}``."""
    if refused.cause is not None:
        raise refused.cause
    if refused.error in ("not_found", "tr2_not_supported"):
        raise HTTPException(status_code=refused.status, detail=refused.detail)
    content = {"detail": refused.detail, "error": refused.error}
    if refused.error == "diagnosis_changed":
        content["diagnosis"] = refused.evidence
    elif refused.evidence is not None:
        content["evidence"] = refused.evidence
    return JSONResponse(status_code=refused.status, content=content)


@router.patch("/{doc_id}/root-type")
@require_permission("project.document.update")
def convert_root_type(
    doc_id: str,
    body: RootTypeConvert,
    request: Request,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Convert a workflow root document between R (requirement) and B (bug).

    Implements NR0066.0003 §5: the type code is part of the document identity
    (doc_id, filename, inbound references), so a plain field update cannot flip it.
    This is allowed ONLY on a pristine root — before the workflow decision is taken
    — and rewrites the identity atomically. Rejections: 404 (missing), 422 (not a
    root / invalid target), 409 (decision already taken or target id collision).

    flowgate.v02.0048 T#10 (D#2 §3.3 C / §4.2): the conversion runs through the engine
    router's v0.1 contact. A Flow owned by a Graph definition (or claimed by both engines)
    is refused with the v0.1 flat 409 (``flow_owned_by_graph`` / ``flow_ownership_conflict``)
    before anything is rewritten — its root binding and start Node keep the old identity
    and a revision is never rewritten. An unassigned Flow converts inside the Flow guard;
    a v0.1 Flow and a document without a group convert exactly as before.
    flowgate.v02.0053 T#1: in that guard a Designer card line holding the root follows the new id.
    0064 T#3 (L0005 2.5~2.8, P0006 §3.2 / §3.5 / §3.6): ``root_conversion.execute_root_conversion`` is the
    one entry point. Inside the guard it judges again, stages the new body file next to the original,
    moves the attachment rows and files, the card lines and the draft cards, and removes the old files
    only after the commit. The response adds ``conversion``; new refusals answer with a flat 409.
    The ``x-canvas-client-id`` header (P0008 §1.1 format; anything else is ignored, never refused) becomes the
    draft card event's ``origin_client_id`` so the requesting tab reads its Canvas once for the answer and the event.
    """
    from flowgate.workspace.document.core.roots import conversion as root_conversion

    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    actor = current_user["user_id"]
    client_id = request.headers.get("x-canvas-client-id") if request is not None else None
    try:
        result = _graph_contact.guarded_root_conversion(
            doc, lambda: root_conversion.execute_root_conversion(doc_id, body.new_type, actor), actor,
            origin_client_id=client_id)
    except root_conversion.ConversionRefused as refused:
        return refused.response()
    if isinstance(result, JSONResponse):
        return result
    return result



@router.patch("/{doc_id}/workflow")
@require_permission("project.document.update")
def update_document_workflow(
    doc_id: str,
    body: WorkflowUpdate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Save finalized workflow steps for R/B workflow-root documents."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    if doc.get("type_code") not in WORKFLOW_ROOT_TYPES:
        raise HTTPException(status_code=400, detail="Only R/B workflow roots can have workflows configured.")

    steps_json = _json.dumps(body.workflow_steps) if body.workflow_steps is not None else None
    updated = document_service.update_document(
        doc_id,
        {"workflow_steps": steps_json},
        actor_user_id=current_user["user_id"],
    )
    return _parse_doc_workflow(updated)


@router.patch("/{doc_id}")
@require_permission("project.document.update")
def update_document(
    doc_id: str,
    body: DocumentUpdate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Update document fields (excluding status changes)."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # F99-5: an existing TR2 is read-only (this route and its RPC alias).
        raise retirement.http_exception("document_update")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=422, detail="No fields to update.")
    return document_service.update_document(doc_id, updates, actor_user_id=current_user["user_id"])


@router.delete("/{doc_id}", status_code=204, response_model=None)
@require_permission("project.document.delete")
def delete_document(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # F99-5: an existing TR2 is kept read-only (the service refuses it as well).
        raise retirement.http_exception("document_delete")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    if str(doc.get("type_code") or "").upper() == WORK_PLAN_TYPE:
        from flowgate.flow.workplan.plan import attachment as wp_attach

        try:
            wp_attach.cleanup_unreferenced(doc, None, strict=True)
        except wp_attach.AttachmentError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={
                    "code": exc.code,
                    "message": exc.message,
                    **exc.details,
                },
            ) from exc
    document_service.delete_document(doc_id, actor_user_id=current_user["user_id"])


@router.post("/{doc_id}/transitions")
@require_permission("project.document.update")
def transition_document(
    doc_id: str,
    body: TransitionRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Perform document state transition (CAS pattern)."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # F99-5: an existing TR2 is read-only (this route and its RPC alias).
        raise retirement.http_exception("document_transition")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    return document_service.transition_state(
        doc_id=doc_id,
        to_state=body.to_state,
        actor_user_id=current_user["user_id"],
        reason=body.reason,
    )


# ── Document type endpoints ──────────────────────────────────────────────────────

@router.get("/types/list")
@require_permission("project.document.read")
def list_document_types(
    project_id: Optional[str] = Query(None),
    series: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> list[dict]:
    """List document types."""
    return document_types.list_types(project_id=project_id, series=series)


@router.post("/types", status_code=201)
@require_permission("project.document_type.manage")
def create_document_type(
    body: DocumentTypeCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Add a custom document type for a specific project."""
    return document_types.extend_type(body.model_dump())


@router.delete("/types/{type_id}", status_code=204, response_model=None)
@require_permission("project.document_type.manage")
def delete_document_type(
    type_id: int,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document type (system types cannot be deleted)."""
    document_types.delete_type(type_id)


# ── Attachments ────────────────────────────────────────────────────────────────
#
# · — the plan is the canonical contract:
#
#   POST   /documents/{doc_id}/attachments             upload (repeat `file` for many)
#   GET    /documents/{doc_id}/attachments             list
#   GET    /documents/{doc_id}/attachments/{name}      download
#   DELETE /documents/{doc_id}/attachments/{name}      delete
#   GET    /documents/{doc_id}/attachments/{name}/read read
#   POST   /documents/{doc_id}/attachments/{name}/copy copy into the source tree
#
# Everything below is a thin shell: parse, delegate to the attachment service, turn an
# AttachmentError into the the plan envelope. All judgement lives in the service, which is
# what lets the compatibility RPC and the canonical REST route share one body instead of one
# route function calling the other.

@router.post("/{doc_id}/attachments", status_code=201)
async def upload_attachment(
    doc_id: str,
    request: Request,
    file: list[UploadFile] = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Upload one or more attachments to a document (P0011 §2).

    Replaces the pre-0060 body wholesale. What went away, and why (L0012 §6, "existing
    behaviour deliberately not followed"): `Path(name).name` sanitizing (lets a backslash path through on
    Linux), the single-shot epoch dedupe (two same-named parts in one request overwrote each
    other), `await file.read()` of the whole body into memory, the legacy
    `projects/*/attachments/{doc_id}` location, and the absolute `str(dest)` in the response
    (NR0003 G4).
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.upload_attachments(
            doc_id,
            list(file or []),
            current_user,
            request.headers.get("content-length"),
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — logged, then answered as the the plan envelope
        return attachments.unexpected(exc, operation="route:upload", doc_id=doc_id).response()
    return JSONResponse(status_code=201, content={"data": data})


@router.get("/{doc_id}/attachments")
async def list_attachments(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
):
    """List a document's attachments (P0011 §3).

    A document with no attachments answers 200 and an empty array — not 404. The card draws
    its empty state from that answer.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.alist_attachments(doc_id)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:list", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


@router.get("/{doc_id}/attachments/{name}")
async def download_attachment(
    doc_id: str,
    name: str,
    current_user: dict = Depends(get_current_user),
):
    """Download one attachment (P0011 §4).

    A read path, so a disposed group or a running AI run does not block it — D0010 §6-1 keeps
    the list and the download alive while the document is read-only.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        path, meta = await attachments.aresolve_download(doc_id, name)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:download", doc_id=doc_id).response()
    return FileResponse(
        path=str(path), media_type=meta["media_type"], headers=meta["headers"]
    )


@router.delete("/{doc_id}/attachments/{name}")
async def delete_attachment(
    doc_id: str,
    name: str,
    current_user: dict = Depends(get_current_user),
):
    """Delete one attachment — file first, then the row (P0011 §5, L0012 §2-8)."""
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.adelete_attachment(doc_id, name, current_user)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:delete", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


@router.get("/{doc_id}/attachments/{name}/read")
async def read_attachment(
    doc_id: str,
    name: str,
    mode: str = Query("auto"),
    encoding: str = Query("utf-8"),
    current_user: dict = Depends(get_current_user),
):
    """Read an attachment's content instead of downloading it (P0011 §6)."""
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.aread_attachment(doc_id, name, mode, encoding)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:read", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


class AttachmentCopyRequest(BaseModel):
    """P0011 §7 body. `group_id: null` means the base checkout, explicitly."""

    target_path: Optional[str] = None
    group_id: Optional[str] = None


@router.post("/{doc_id}/attachments/{name}/copy", status_code=201)
async def copy_attachment_to_source(
    doc_id: str,
    name: str,
    body: AttachmentCopyRequest,
    current_user: dict = Depends(get_current_user),
):
    """Copy an attachment into the project source tree (P0011 §7).

    Called by whoever works on the source, never by the attachment card — the approved deck
    has no copy button and D0010 §6-7 refuses to invent one.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.acopy_to_source(
            doc_id, name, body.target_path, body.group_id, current_user
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:copy", doc_id=doc_id).response()
    return JSONResponse(status_code=201, content={"data": data})
