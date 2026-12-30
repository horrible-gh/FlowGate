"""Helpers of the single-document routes: attachment permission, review and test-run loading, body save staging.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

import json as _json
from pathlib import Path
from typing import Optional
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from flowgate.workspace.conversation.repository import conversation_turns as conv_turn_store
from flowgate.workspace.document import attachments
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.roots import live as _live_root
from flowgate.workspace.document.core.roots.conversion_errors import ConversionRefused
from flowgate.workspace.conversation.turns import turn as conversation_turn_service

from flowgate.workspace.document.core.routes_common import (
    _reject_if_group_disposed, _reject_if_group_ai_running, _document_file_path,
    _broadcast_document_refresh,
)


async def _attachment_permission_refusal(doc_id: str, user: Optional[dict], permission: str):
    """Resolve the attachment routes' project permission.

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
    """Report whether a test is running somewhere in this group for the action bar.

    On failure this reports ``active=None`` (unconfirmed), not ``False``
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
    """Body read used only when building an unevaluated verdict.

    A document's body lives in a file, not in the documents row (there is no `doc['content']`),
    so it is read directly here. The caller orders things so this runs only for a checked type
    with no stored verdict, and this function itself never opens the file for a non-target
    type — document detail is hit on every tab open and every SSE refresh, so this avoids
    adding one more disk read to every document.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    if str(doc.get("type_code") or "").upper() not in tool_registry.MUTATING_STEP_TYPES:
        return None
    from flowgate.delivery.report.commit import scope as tr_scope_service

    if tr_scope_service.is_read_only_source(doc.get("meta")):
        return None  # a read-only TS/TSR draws no card, so its body is not needed
    try:
        path = _document_file_path(doc)
    except HTTPException:
        return None
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8")


def _conversation_compat_block(doc_id: str, projection: bool) -> dict:
    """Compatibility summary for an old link into a CH document.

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


def stage_body_save(doc: dict, *, relative: str, size: int, actor_user_id: str, source: str,
                    write_file=None, canvas_event: bool = True, after_guard: Optional[list] = None) -> dict:
    """The rows of a body save, inside the caller's guard transaction.

    The document row points at ``relative``; ``write_file`` (when given) puts the bytes there; the save evidence
    (``record_body_saved`` with ``source``) is written in the same transaction and the document refresh is queued
    after the commit, with the Canvas' document event unless ``canvas_event`` is off. The content PATCH above writes
    its file here.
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


def _refuse_test_card_ts(doc: dict) -> None:
    """A test card's TS is written through the scenario API only: a body save (whole body, brief or structured
    cases) of it is refused 409 ``scenario_is_api_only`` with the scenario API's places
    (``test_cycle.api_only_refusal``). Called after the route's own permission and before the card document gate,
    so a permitted caller gets these places and not the gate's bare ``card_document_edit_required``."""
    from flowgate.shared import ai_run_ports  # noqa: PLC0415 — the card owns the cycle
    refusal = ai_run_ports.api_only_refusal(doc)
    if refusal is not None:
        raise HTTPException(status_code=409, detail=refusal)


def _save_write_checks(doc: dict) -> None:
    if str(doc.get("type_code") or "").upper() == "WP":
        raise HTTPException(status_code=410, detail={"code": "work_plan_retired"})
    _refuse_test_card_ts(doc)
    # Before the card document gate, which answers a card's old root with a bare ``card_document_edit_required``.
    refusal = _live_root.converted_root_refusal(doc)
    if refusal is not None:
        raise ConversionRefused(refusal["error"], body=refusal)
    from flowgate.flow.graph.ports import card_document_ports
    card_document_ports.write_gate("none", doc)
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    if str(doc.get("type_code") or "").upper() == "TR2":
        raise HTTPException(
            status_code=409,
            detail="Use the TR2 document endpoint with expected_revision.",
        )
    # Migrated conversations (CH) do not accept full-body replacements.
    # Removing only the UI edit entry point still lets
    # old bookmarks and direct calls perform the same action. A migrated conversation's file is an unused
    # shell (get_document_content above returns a projection of turns), so leaving this entry open
    # would return a successful-save response without changing the conversation at all.
    # Unmigrated conversations (pending/in_progress/failed) still use the file as their source of truth and save normally.
    # Keep the session-family HTTPException(detail) envelope.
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


def _recovery_refused_response(refused) -> JSONResponse:
    """Preserve the existing envelopes — 404, the disposal 409, the AI run 423 and the TR2 409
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
