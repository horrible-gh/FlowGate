"""Outbound document reads: outline, section, meta, relations, download and the full document GET.

The routes here sit on their own ``router``. ``v1_routes`` includes it after all of its own
routes, so the outbound document routes are registered in the same order as before and the
one-segment ``/document/{doc_id}`` route still comes after ``/document/path``.
``v1_routes`` re-exports every name defined here.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response

from flowgate.infra.db.resilience import unavailable
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.question.q import get_answers_for_document
from flowgate.ai.invoke import response_slim as ai_response_slim
from flowgate.workspace.document.core.lookup import outline as outline_svc
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.workspace.document.core.v1_routes_shared import (
    _attachment_briefs, _content_state, _download_available, _document_filename, _fail, _fail_with,
    _load_reviews, _load_test_runs, _parse_rejection_history, _resolve_live_content,
    _validate_document_read_scope, _validate_outbound_doc_id, verify_bearer,
)

router = APIRouter()


# ── Four partial-read endpoints ─────────────────
#
# Until now, opening a document dragged the entire body along. The four endpoints below are
# ways to fetch only the part you need, and they are **all additive**: no field is removed
# from, and no meaning changed in, the existing `GET /document/{doc_id}` response.
#
# Not one line of computation lives here. Outlines, sections and coordinates are all done by
# document_outline_service, and this file only repackages the result into the shape the plan
# fixed — so one named number never differs per screen ('s purpose).


def _document_text(doc: dict):
    """Build the text partial reads work on, from the same canonical body the document GET returns."""
    content = _resolve_live_content(doc)
    if content is None:
        return None
    return outline_svc.DocumentText.from_raw(content)


def _load_for_query(request: Request, doc_id: str, revision_no: Optional[int]):
    """Shared validation for all four reads; check order matters.

    1 token → 2 doc_id format → 3 document exists → 6 revision_no match. Reading the body (7)
    comes after, but a 409 must carry ``content_sha256``, so the file is
    read up front. If unreadable only the fingerprint is null and the order is preserved.

    **Check 6 (409) coming before check 8 (404)** is the heart of this order. Answering "no
    such section" for a stale locator makes the worker think a heading was deleted and hunt in the wrong place.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth, None, None
    # The three reads below slim their answer for an AI token only.
    ai_response_slim.remember_auth(request, auth)

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc)), None, None

    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist"), None, None
    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error, None, None

    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
        text = outline_svc.DocumentText.from_raw(content) if content is not None else None
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail_with(500, "An error occurred while reading the document content"), None, None
    current = int(doc.get("revision_no", 0) or 0)
    if revision_no is not None and int(revision_no) != current:
        return _fail_with(
            409,
            f"revision changed: requested r{int(revision_no)}, current r{current}",
            {
                "doc_id": doc_id,
                "requested_revision_no": int(revision_no),
                "current_revision_no": current,
                "content_sha256": text.content_sha256 if text is not None else None,
            },
        ), None, None
    return None, doc, text


@router.get("/document/{doc_id}/outline")
def get_document_outline(
    request: Request,
    doc_id: str,
    max_level: int = Query(outline_svc.MAX_HEADING_LEVEL),
    revision_no: Optional[int] = Query(None),
):
    """Outline lookup. Not one character of the body is included.

    A document with no headings gets 200 and an empty ``items``. A 404 would make the worker
    think the document itself is missing — common, since requirement (R) documents are usually short prose.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err
    if text is None:
        return _fail_with(404, f"document body is not readable: {doc_id}",
                          {"content_state": _content_state(doc, None)})

    # max_level is only a display depth, so an out-of-range value is clamped rather than
    # rejected. Bouncing one outline read with a 422 buys nothing in unattended work.
    level = max(1, min(int(max_level), outline_svc.MAX_HEADING_LEVEL))
    items, truncated = outline_svc.outline_items(text, level)
    return JSONResponse(content=ai_response_slim.for_ai(request, {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": int(doc.get("revision_no", 0) or 0),
        "content_sha256": text.content_sha256,
        "title": doc.get("title"),
        "type": doc.get("type_code"),
        "document_lines": text.document_lines,
        "document_chars": text.document_chars,
        "body_line_start": text.body_line_start,
        "section_total": text.section_total,
        "content_state": "readable",
        "max_level": level,
        "truncated": truncated,
        "items": items,
        # The card this document belongs to (card_ref, card_name, slot, node_key); null for none (CH etc.).
        "card": _document_card(doc),
    }, keep=ai_response_slim.OUTLINE_KEEP + ("card",), whole=ai_response_slim.OUTLINE_WHOLE))


@router.get("/document/{doc_id}/section")
def get_document_section(
    request: Request,
    doc_id: str,
    section: Optional[str] = Query(None),
    section_id: Optional[str] = Query(None),
    lines: Optional[str] = Query(None),
    chars: Optional[str] = Query(None),
    include_children: bool = Query(True),
    max_chars: Optional[int] = Query(None),
    revision_no: Optional[int] = Query(None),
):
    """Section read.

    Send **exactly one** of ``section``/``section_id``/``lines``/``chars``. Whether found by
    name or by line number the same locator comes back, so outline → section read → search
    results all chain together.

    Past the cap it returns whole lines only, **never cutting mid-line**, along with a
    ``next_locator`` to continue from. That is why ``chars`` can be less than ``max_chars``.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err
    if text is None:
        return _fail_with(404, f"document body is not readable: {doc_id}",
                          {"content_state": _content_state(doc, None)})

    rev = int(doc.get("revision_no", 0) or 0)
    try:
        limit = outline_svc.clamp_max_chars(max_chars)
        resolved = outline_svc.resolve_locator(
            text, doc_id, rev,
            section=section, section_id=section_id, lines=lines, chars=chars,
            include_children=include_children,
        )
    except outline_svc.LocatorError as exc:
        return _fail_with(exc.status, exc.message, exc.extra)

    last_line, truncated = outline_svc.cut_to_limit(
        text, resolved.line_start, resolved.line_end, limit
    )
    enclosing = resolved.item or outline_svc.enclosing_section(text.items, resolved.line_start)
    locator = outline_svc.build_locator(
        text, doc_id, rev, resolved.line_start, last_line, enclosing
    )
    next_locator = None
    if truncated:
        # Continuation keeps pointing at the same section and only advances the start line; the end stays the section's end.
        next_locator = outline_svc.build_locator(
            text, doc_id, rev, last_line + 1, resolved.line_end, enclosing,
            char_start=text.char_start_of(last_line + 1),
            char_end=text.char_end_of(resolved.line_end),
        )

    return JSONResponse(content=ai_response_slim.for_ai(request, {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": rev,
        "content_sha256": text.content_sha256,
        "content_state": "readable",
        "resolved_by": resolved.resolved_by,
        "ambiguous": resolved.ambiguous,
        "candidates": resolved.candidates,
        "include_children": include_children,
        "locator": locator,
        # text includes the heading line itself, so pasting what you receive reproduces the original.
        "heading": text.heading_line_text(enclosing),
        "text": text.slice_lines(resolved.line_start, last_line),
        "chars": locator["char_end"] - locator["char_start"],
        "lines": last_line - resolved.line_start + 1,
        "body_line_start": text.body_line_start,
        "document_lines": text.document_lines,
        "document_chars": text.document_chars,
        "truncated": truncated,
        "next_locator": next_locator,
    }, keep=ai_response_slim.SECTION_KEEP, whole=ai_response_slim.SECTION_WHOLE))


@router.get("/document/{doc_id}/meta")
def get_document_meta(
    request: Request,
    doc_id: str,
    revision_no: Optional[int] = Query(None),
):
    """Everything except the body.

    The existing ``GET /document/{doc_id}`` response minus ``content``, plus ``answers_count``
    and ``body``. **The ``content`` key is absent entirely** — leaving it ``null`` would be
    indistinguishable from a document whose body is empty.

    A missing or unreadable file still gets 200: the document card (title, status, review
    state, revision) must be drawable independently of the body.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err

    if text is None:
        body = {
            "present": False, "chars": 0, "lines": 0, "body_line_start": 1,
            "section_total": 0, "content_sha256": None, "outline_url": None,
        }
    else:
        path = request.url.path
        outline_url = (path[: -len("/meta")] + "/outline") if path.endswith("/meta") else None
        body = {
            "present": True,
            "chars": text.document_chars,
            "lines": text.document_lines,
            "body_line_start": text.body_line_start,
            "section_total": text.section_total,
            "content_sha256": text.content_sha256,
            "outline_url": outline_url,
        }

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "type": doc.get("type_code"),
        "title": doc.get("title"),
        "status": doc.get("status"),
        "revision_no": int(doc.get("revision_no", 0) or 0),
        "owner_id": doc.get("owner_id"),
        "triggered_by": doc.get("triggered_by"),
        "group_id": doc.get("group_id"),
        "project": doc.get("project_id"),
        "module": doc.get("module"),
        "branch": doc.get("branch", "main"),
        "stored_path": doc.get("file_path"),
        "doc_review_status": doc.get("doc_review_status"),
        "rejection_reason": doc.get("rejection_reason"),
        "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }
    resp["ai_review"], resp["ai_review_history"] = _load_reviews(doc_id)
    resp["test_run"], resp["test_run_history"] = _load_test_runs(doc_id)
    # Use the existing lookup if you need answer contents; the point here is to omit bodies, so only counts.
    from flowgate.workspace.project.repository import groups as db_groups
    group = db_groups.get_by_id(doc.get("group_id")) if doc.get("group_id") else None
    resp["group_title"] = (group.get("title") if group and
                           group.get("project_id") == doc.get("project_id") else None)
    resp["answers_count"] = len(get_answers_for_document(doc_id) or [])
    # The card this document belongs to (card_ref, card_name, slot, node_key); null for none (CH etc.).
    resp["card"] = _document_card(doc)
    body["state"] = _content_state(doc, text)
    resp["body"] = body
    resp["content_state"] = body["state"]
    return JSONResponse(content=ai_response_slim.for_ai(request, resp, keep=("group_title", "card")))


def _document_card(doc: dict) -> Optional[dict]:
    """The ``card`` block of a document read: which card holds it, so an AI names it ``F77-12(card title)`` rather
    than by its doc_id. None for a document no card holds; a single call, the list route does the whole group."""
    from flowgate.flow.card.identity import document_cards
    return document_cards.document_card(doc.get("doc_id"), doc.get("group_id"))


_RELATIONS_REFERENCED_BY_MAX = 50


def _doc_brief(doc_id: Optional[str]) -> Optional[dict]:
    """One document row for a relations response; only the id survives if the target was deleted."""
    if not doc_id:
        return None
    row = db_docs.get_by_id(doc_id)
    if row is None:
        return {"doc_id": doc_id, "type": None, "title": None, "status": None}
    return {
        "doc_id": row.get("doc_id"),
        "type": row.get("type_code"),
        "title": row.get("title"),
        "status": row.get("status"),
    }


def _doc_seq(row: dict) -> int:
    """Position within the bundle; when the ``seq`` column is empty it is read off the doc_id tail."""
    seq = row.get("seq")
    if isinstance(seq, int):
        return seq
    try:
        return int(str(seq))
    except (TypeError, ValueError):
        pass
    numeric = doc_code_seq_text((row.get("doc_id") or "").rsplit(".", 1)[-1])
    return int(numeric) if numeric is not None else 0


def _workflow_item_brief(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    return {
        "item_seq": item.get("item_seq"),
        "type": item.get("type"),
        "label": item.get("label"),
        "status": item.get("status"),
        "result_doc_id": item.get("result_doc_id"),
    }


_WORKFLOW_UNDECIDED = {
    "root_doc_id": None, "doc_class": None, "decided": False, "item_seq": None,
    "type": None, "label": None, "status": None, "prev_item": None, "next_item": None,
    "orphan": False, "candidate_slots": [],
}


def _candidate_slots(items: list) -> list:
    """Reduce sequence items to the item_seq/type/empty triple the client needs
    to decide whether an orphaned document has anywhere to recover into.
    """
    return [
        {
            "item_seq": item.get("item_seq"),
            "type": item.get("type"),
            "empty": not bool(item.get("result_doc_id")),
        }
        for item in items
    ]


def _relations_workflow(doc_id: str, group_id: Optional[str] = None) -> dict:
    """Which workflow slot this is; with no decision it returns a set of all-null values."""
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    try:
        sequence = db_wfseq.get_sequence_for_member_doc(doc_id)
    except Exception:  # noqa: BLE001 — a relations lookup must not die over the workflow
        sequence = None
    try:
        orphan = db_wfseq.is_orphaned_workflow_member(doc_id)
    except Exception:  # noqa: BLE001
        orphan = False
    if not sequence and orphan:
        # An orphaned document is never any slot's result_doc_id, so
        # get_sequence_for_member_doc above can never resolve it — this is the fallback
        # to the group's R/B root that lets an orphan still discover its candidate slots.
        try:
            sequence = db_wfseq.find_sequence_by_group_root(group_id)
        except Exception:  # noqa: BLE001
            sequence = None
    if not sequence:
        undecided = dict(_WORKFLOW_UNDECIDED)
        undecided["orphan"] = orphan
        undecided["candidate_slots"] = []
        return undecided
    try:
        items = db_wfseq.get_sequence_items(sequence["id"]) or []
    except Exception:  # noqa: BLE001
        items = []

    candidate_slots = _candidate_slots(items)
    root_doc_id = sequence.get("doc_id")
    mine_idx = None
    for idx, item in enumerate(items):
        if item.get("result_doc_id") == doc_id:
            mine_idx = idx
            break
    if mine_idx is None:
        # This document is not yet registered as any slot's output (the R that owns the workflow, say).
        return {
            "root_doc_id": root_doc_id,
            "doc_class": items[0].get("doc_class") if items else None,
            "decided": True,
            "item_seq": None, "type": None, "label": None, "status": None,
            "prev_item": None, "next_item": None, "orphan": orphan,
            "candidate_slots": candidate_slots,
        }
    mine = items[mine_idx]
    return {
        "root_doc_id": root_doc_id,
        "doc_class": mine.get("doc_class"),
        "decided": True,
        "item_seq": mine.get("item_seq"),
        "type": mine.get("type"),
        "label": mine.get("label"),
        "status": mine.get("status"),
        "prev_item": _workflow_item_brief(items[mine_idx - 1] if mine_idx > 0 else None),
        "next_item": _workflow_item_brief(
            items[mine_idx + 1] if mine_idx + 1 < len(items) else None
        ),
        "orphan": False,
        "candidate_slots": candidate_slots,
    }


@router.get("/document/{doc_id}/relations")
def get_document_relations(
    request: Request,
    doc_id: str,
    revision_no: Optional[int] = Query(None),
):
    """Relations lookup. **The body is never read.**

    Gathers what this document came from (``triggered_by``), what it points at (``target``),
    what points back at it (``referenced_by``), its neighbours in the same bundle, and which
    workflow slot it is. No new table, no new column — it only reads values that already exist.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")

    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error
    current = int(doc.get("revision_no", 0) or 0)
    if revision_no is not None and int(revision_no) != current:
        return _fail_with(
            409,
            f"revision changed: requested r{int(revision_no)}, current r{current}",
            {"doc_id": doc_id, "requested_revision_no": int(revision_no),
             "current_revision_no": current, "content_sha256": None},
        )

    from flowgate.workspace.document.repository import document_revisions as db_revisions
    from flowgate.workspace.project.repository import groups as db_groups

    group_id = doc.get("group_id")
    group_row = db_groups.get_by_id(group_id) if group_id else None
    siblings = db_docs.get_documents_by_group_id(group_id) if group_id else []
    siblings.sort(key=lambda r: (_doc_seq(r), r.get("created_at") or "", r.get("doc_id") or ""))
    position = next(
        (i for i, r in enumerate(siblings) if r.get("doc_id") == doc_id), None
    )
    prev_doc = _doc_brief(siblings[position - 1]["doc_id"]) if position else None
    next_doc = (
        _doc_brief(siblings[position + 1]["doc_id"])
        if position is not None and position + 1 < len(siblings) else None
    )

    referrers = db_docs.get_documents_by_target_id(doc_id) if doc_id else []
    referenced_by = [
        {"doc_id": r.get("doc_id"), "type": r.get("type_code"),
         "title": r.get("title"), "status": r.get("status")}
        for r in referrers[:_RELATIONS_REFERENCED_BY_MAX]
    ]

    try:
        revisions = db_revisions.list_by_doc(doc_id) or []
    except Exception:  # noqa: BLE001
        revisions = []

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": current,
        "group": {
            "group_id": group_id,
            "title": (group_row or {}).get("title"),
            "seq": _doc_seq(doc),
            "document_total": len(siblings),
            "prev_doc": prev_doc,
            "next_doc": next_doc,
        },
        "triggered_by": _doc_brief(doc.get("triggered_by")),
        "target": _doc_brief(doc.get("target_id")),
        "referenced_by": referenced_by,
        "superseded_by": _doc_brief(doc.get("superseded_by")),
        "workflow": _relations_workflow(doc_id, group_id),
        # Revision history only. The body of each revision is not served here.
        "revisions": [
            {
                "revision_no": r.get("revision_no"),
                "created_at": r.get("created_at"),
                "edit_reason": r.get("edit_reason"),
                "linked_doc_id": r.get("linked_doc_id"),
                "backup_path": r.get("backup_path"),
            }
            for r in revisions
        ],
        "answers_count": len(get_answers_for_document(doc_id) or []),
        "ai_review_count": len(_load_reviews(doc_id)[1]),
        "test_run_count": len(_load_test_runs(doc_id)[1]),
    }
    if len(referrers) > _RELATIONS_REFERENCED_BY_MAX:
        resp["referenced_by_truncated"] = True
    return JSONResponse(content=resp)


@router.get("/document/{doc_id}/download")
def download_document(request: Request, doc_id: str):
    """Download the current canonical Markdown using document-read authorization."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        _validate_outbound_doc_id(doc_id)
        filename = _document_filename(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error
    if not _download_available(doc):
        return _fail(404, "This document has no readable Markdown artifact")
    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail(500, "An error occurred while reading the document content")
    if content is None:
        return _fail(500, "An error occurred while reading the document content")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/document/{doc_id}")
def get_document(request: Request, doc_id: str):
    """Retrieve document content and metadata.

    A card display id (``flowgate.v02test.F77-12``, ``F77-12``) opens the card's representative document (its work
    instruction, else its requirement / bug document); a Flow id (``F77``) its root. The answer then carries
    ``requested_id`` and the stored ``doc_id``; a stored doc_id is read exactly as before."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    requested = doc_id
    alias = _resolve_display_id(auth, doc_id)
    if alias is not None:
        if not alias:
            return _fail(404, f"No card or Flow with a document matches {requested}")
        doc_id = alias["doc_id"]

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))

    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {requested} does not exist")

    from flowgate.ai.source.auth_outbound import _jwt_user

    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error

    file_path = doc.get("file_path")
    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail(500, "An error occurred while reading the document content")

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "type": doc.get("type_code"),
        "title": doc.get("title"),
        "status": doc.get("status"),
        "revision_no": doc.get("revision_no", 0),
        "owner_id": doc.get("owner_id"),
        "triggered_by": doc.get("triggered_by"),
        "group_id": doc.get("group_id"),
        "project": doc.get("project_id"),
        "module": doc.get("module"),
        "branch": doc.get("branch", "main"),
        "stored_path": doc.get("file_path"),
        "content": content,
        "content_state": content_state,
        "download_available": _download_available(doc),
        "doc_review_status": doc.get("doc_review_status"),
        "rejection_reason": doc.get("rejection_reason"),
        "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }
    if auth.get("_is_user_jwt") or _validate_document_read_scope(auth, doc, doc_id) is None:
        from flowgate.workspace.document import attachments

        try:
            resp["attachments"] = _attachment_briefs(doc_id)
        except attachments.AttachmentError as exc:
            return exc.response()
    else:
        resp["attachments"] = []
    user = _jwt_user(auth)
    if user is not None:
        from flowgate.account.identity.rbac import capabilities

        resp["capabilities"] = capabilities.project(user, doc, doc)
    qa_pairs = get_answers_for_document(doc_id)
    if qa_pairs:
        resp["answers"] = qa_pairs
    resp["ai_review"], resp["ai_review_history"] = _load_reviews(doc_id)
    resp["test_run"], resp["test_run_history"] = _load_test_runs(doc_id)
    from flowgate.flow.card.identity import card_numbers
    card = card_numbers.card_of_document(doc_id, doc.get("group_id"))
    resp["card_ref"] = card["card_ref"] if card else None
    if requested != doc_id:
        resp["requested_id"] = requested
    return JSONResponse(content=resp)


def _resolve_display_id(auth, text: str) -> Optional[dict]:
    """The one Flow / card a display id names among the projects this caller reads (with a document); ``{}`` for
    a display id naming none (or several); None when ``text`` is no display id (a stored doc_id never is one)."""
    from flowgate.flow.card.identity import card_ids
    from flowgate.flow.card.identity import card_numbers
    if card_ids.parse(text, allow_bare=False, allow_local=False) is None:
        return None
    from flowgate.ai.source.auth_outbound import readable_projects
    found = [ref for ref in card_numbers.resolve(text, allowed_projects=readable_projects(auth), allow_bare=False)
             if ref.get("doc_id")]
    return found[0] if len(found) == 1 else {}
