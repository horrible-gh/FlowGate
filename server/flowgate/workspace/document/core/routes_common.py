"""Shared pieces of the documents router: the router object, group guards, constants and file path helpers.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import logging as _logging
import re as _re
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_TYPE,
)
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage.paths import get_storage_root
from flowgate.flow.graph.http import v01_contact as _graph_contact  #

_log = _logging.getLogger("flowgate.workspace.document.core.routes")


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
