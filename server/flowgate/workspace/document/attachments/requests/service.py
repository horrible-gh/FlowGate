"""AI attachment upload requests — intake, preview, decision, expiry and recovery.

(final design, approved at seq 11). One structure for chat and
card AI runs::

    AI run --(file)--> intake: authorize, validate, stage + sha256, row(pending) --> {request_id}
                                                         (the AI never waits and keeps working)
    person (chat UI / card attachments tab) --decision--> approve: re-resolve the card's live
                                                          document, register (keep both / overwrite)
                                                          reject / expire: staged file removed

Lifecycle separation (the most important rule of the design)
    A request is bound to its AI run only through the audit columns ``ai_run_id`` /
    ``graph_run_id`` / ``token_id``. No run hook (finalize, cancel, startup command recovery)
    touches these rows, a finished run never closes a pending request, and a decision never
    reads the run's token or scratch: the staged copy lives in a server-owned area and every
    fact the decision needs is copied into the row at intake. Requests only end by a person's
    decision or by their own retention period.

Target
    Always a card (Flow node): ``(target_flow_id, target_node_key)``. A card worker cannot
    choose it — the server takes the node its attempt is bound to. A chat names a card of the
    Flow the chat belongs to (the chat token's group). ``target_doc_id`` is the card's live
    document when the request was made; an approval sends the document the screen showed
    (``expected_doc_id``) and is refused with 409 ``attachment_target_changed`` unless that is
    still the card's live document *inside the document guard*. Nothing ever follows a changed
    target on its own, so a file can never land in a document nobody looked at.

Group lock
    The decision route is exempt from the group AI-run lease (``mutation_policy``) and this
    module never calls the lease check, so a person can approve while an AI works in the same
    group. The other guards stay: archived / disposed group, the document guard an R<->B
    conversion holds, and the attachment-room identity. Overwriting is refused while an AI run
    is active in the group (it may be reading that file); keeping both is always possible.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db
from flowgate.infra.db.connection import now_iso

from flowgate.workspace.document.attachments.requests import settings as request_settings
from flowgate.workspace.document.attachments.constants import (
    ATTACH_COPY_CHUNK_BYTES,
    ATTACH_MAX_COUNT_PER_DOC,
    ATTACH_STREAM_CHUNK_BYTES,
)
from flowgate.workspace.document.attachments.errors import AttachmentError
from flowgate.workspace.document.attachments.requests.staging import (  # noqa: F401 - re-exported
    _emit, _hash_file, _IMAGE_MAGIC, _JST, _later, _new_id, _no_links, _O_BINARY, _remove_staging, _user_id,
    _valid_id, BACKUP_NAME, BLOB_NAME, CARD_SCOPES, CONFLICT_MODES, DECISIONS, EVENT, has_permission, ID_PREFIX,
    logger, NOTE_MAX_CHARS, ORPHAN_GRACE_SEC, REQUEST_KINDS, RequestError, require_permission, RESERVED_PREFIX,
    _inside_jail, _remove_folder, staged_file, staged_path, staging_copies, staging_dir, staging_root, staging_roots,
    SWEEP_INTERVAL_SEC,
)
from flowgate.workspace.document.attachments.requests.intake import (  # noqa: F401 - re-exported
    _assert_flow_open, _card_requester, _chat_requester, _check_quotas, _checked_name, _graph_error,
    _project_card, _provider_name, _require_kind, _Sink, _source_root, _store, Intake, parse_meta, Requester,
    requester_from_raw_token, requester_from_run, TargetView,
)
from flowgate.workspace.document.attachments.requests.retention import (  # noqa: F401 - re-exported
    _copy_plain, _restore_backup, expire_due, recover, sweep_orphans,
)
from flowgate.workspace.document.attachments.requests.views import (  # noqa: F401 - re-exported
    _BOMS, _conflict, _image_type, _previewable, ai_result, chat_groups, content, get_row, list_for_chat,
    list_for_node, pending_counts, preview, public, readable_row,
)
from flowgate.workspace.document.core.roots.live import conversion_mark

_sweep_lock = threading.Lock()


# Seam for tests: the real resolver reads the Canvas projection.
card_resolver: Callable[[str, str], TargetView] = _project_card


def flow_document(docs: list) -> Optional[dict]:
    """The document of a Flow its attachments are filed on: the first current root, else the first document.

    A root an R↔B conversion handed over is history and is never chosen; None when nothing else is left.
    """
    from flowgate.workspace.document.repository import documents as db_documents

    roots = db_documents.current_roots(docs)
    return roots[0] if roots else next((doc for doc in docs if conversion_mark(doc, "converted_to") is None), None)


def resolve_card(flow_id: str, node_key: str) -> TargetView:
    if node_key == "__flow__":
        from flowgate.infra.db.connection import get_store
        from flowgate.workspace.project.repository import groups
        group = groups.get_by_id(flow_id)
        if not group:
            raise RequestError(404, "attachment_target_flow_not_found", "Flow not found")
        docs = get_store()._fetch_all(
            "SELECT * FROM documents WHERE group_id = ? AND project_id = ? ORDER BY seq, doc_id",
            [flow_id, group["project_id"]])
        doc = flow_document(docs)
        if not doc:
            raise RequestError(409, "attachment_target_document_missing", "The Flow has no document yet")
        return TargetView(flow_id, "__flow__", True, doc["doc_id"], group.get("title") or flow_id)
    try:
        return card_resolver(flow_id, node_key)
    except RequestError:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code == "flow_not_found":
            raise RequestError(404, "attachment_target_flow_not_found", "the target Flow does not exist") from exc
        logger.warning("attachment request card resolve failed flow=%s node=%s", flow_id, node_key, exc_info=True)
        raise RequestError(409, "attachment_target_unavailable",
                           "the target card could not be read right now; try again") from exc


def _target_for(requester: Requester, target: Any) -> TargetView:
    # New requests belong to the bound Flow. Explicit legacy targets remain readable
    # and approvable so pending approvals and old CLI prompts are not invalidated.
    if target in (None, {}):
        _assert_flow_open(requester.flow_id)
        return resolve_card(requester.flow_id, "__flow__")
    if requester.origin == "card":
        if target not in (None, {}) and not (
            isinstance(target, dict) and set(target) <= {"flow_id", "node_key"}
            and target.get("flow_id") in (None, requester.flow_id)
            and target.get("node_key") in (None, requester.node_key)
        ):
            raise RequestError(422, "attachment_request_target_fixed",
                               "a card worker's attachment always goes to its own card; omit target")
        _assert_flow_open(requester.flow_id)
        view = resolve_card(requester.flow_id, str(requester.node_key or ""))
        if not view.exists:
            raise RequestError(409, "attachment_target_unavailable", "this run's card is no longer on the Flow")
        return view
    if not isinstance(target, dict) or not isinstance(target.get("node_key"), str) or not target["node_key"].strip():
        raise RequestError(422, "attachment_request_target_required",
                           "target.node_key (a card of this chat's Flow) is required")
    if set(target) - {"flow_id", "node_key"}:
        raise RequestError(422, "attachment_request_invalid", "target accepts flow_id and node_key only")
    flow_id = target.get("flow_id") or requester.flow_id
    if flow_id != requester.flow_id:
        raise RequestError(403, "attachment_target_outside_flow",
                           "a chat can only attach to cards of the Flow it belongs to")
    _assert_flow_open(flow_id)
    view = resolve_card(flow_id, target["node_key"].strip())
    if not view.exists:
        raise RequestError(404, "attachment_target_card_not_found", "no such card on this chat's Flow",
                           node_key=target["node_key"].strip())
    if not view.doc_id:
        raise RequestError(409, "attachment_target_document_missing",
                           "that card has no document yet; attachments belong to a card's document")
    return view


def _prepare(requester: Requester, intake: Intake, raw_name: Optional[str], size_hint: Optional[int]):
    policy = request_settings.effective(requester.project_id)
    safe = _checked_name(intake.filename or raw_name, policy)
    view = _target_for(requester, intake.target)
    if size_hint is not None and size_hint > int(policy["max_file_bytes"]):
        raise RequestError(413, "attachment_request_too_large",
                           f"the file exceeds the {policy['max_file_bytes']} byte limit",
                           limit_bytes=int(policy["max_file_bytes"]))
    _check_quotas(requester, view, policy, size_hint)
    return policy, safe, view


def create_from_stream(requester: Requester, meta: Any, raw_name: Optional[str], read_chunk: Callable[[int], bytes],
                       size_hint: Optional[int] = None) -> dict:
    """Synchronous intake of one file whose bytes come from ``read_chunk(n)`` (b"" = end)."""
    intake = parse_meta(meta)
    policy, safe, view = _prepare(requester, intake, raw_name, size_hint)
    request_id = _new_id()
    blob = staging_dir(requester.project_id, request_id) / BLOB_NAME
    sink = _Sink(blob, int(policy["max_file_bytes"]))
    try:
        while True:
            chunk = read_chunk(ATTACH_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            sink.write(chunk)
        size, sha256 = sink.finish()
        return _store(requester, intake, raw_name, safe, view, policy, request_id, size, sha256)
    except BaseException:
        sink.abort()
        _remove_staging(requester.project_id, request_id)
        raise


async def acreate_from_upload(requester: Requester, meta: Any, upload) -> dict:
    """Async intake of a multipart part (``UploadFile``); blocking work runs off the event loop."""
    import anyio.to_thread

    intake = parse_meta(meta)
    raw_name = getattr(upload, "filename", None)
    policy, safe, view = await anyio.to_thread.run_sync(_prepare, requester, intake, raw_name, None)
    request_id = _new_id()
    blob = staging_dir(requester.project_id, request_id) / BLOB_NAME
    sink = await anyio.to_thread.run_sync(_Sink, blob, int(policy["max_file_bytes"]))
    try:
        while True:
            chunk = await upload.read(ATTACH_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            await anyio.to_thread.run_sync(sink.write, chunk)
        size, sha256 = await anyio.to_thread.run_sync(sink.finish)
        return await anyio.to_thread.run_sync(
            _store, requester, intake, raw_name, safe, view, policy, request_id, size, sha256)
    except BaseException:
        sink.abort()
        await anyio.to_thread.run_sync(_remove_staging, requester.project_id, request_id)
        raise


def create_from_source_path(requester: Requester, tool_input: Any) -> dict:
    """API providers: ``{source_path, filename?, note?, target?}`` — a file of the run's worktree."""
    from flowgate.workspace.document.attachments.service import _seal_under_root, _validate_target_path

    if not isinstance(tool_input, dict):
        raise RequestError(422, "attachment_request_invalid", "input must be an object")
    payload = dict(tool_input)
    source_path = payload.pop("source_path", None)
    try:
        segments = _validate_target_path(source_path)
    except AttachmentError as exc:
        raise RequestError(422, "attachment_request_invalid_path", "source_path must be a worktree-relative path",
                           reason=exc.details.get("reason")) from exc
    root = _source_root(requester)
    try:
        path = _seal_under_root(root, segments)
    except AttachmentError as exc:
        raise RequestError(403, "attachment_request_path_outside_root", "source_path resolves outside the worktree") from exc
    if not path.is_file() or path.is_symlink():
        raise RequestError(404, "attachment_request_source_not_found", "no regular file at source_path",
                           source_path="/".join(segments))
    size_hint = path.stat().st_size
    if "filename" not in payload or payload.get("filename") in (None, ""):
        payload["filename"] = segments[-1]
    with open(path, "rb") as fh:
        return create_from_stream(requester, payload, segments[-1], fh.read, size_hint=size_hint)


# ── decision ─────────────────────────────────────────────────────────────────

def _load_doc(doc_id: str) -> dict:
    from flowgate.workspace.document.repository import documents as db_documents

    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise RequestError(409, "attachment_target_changed", "the target document no longer exists",
                           expected_doc_id=doc_id)
    return doc


def _assert_doc_mutable(doc: dict) -> None:
    from fastapi import HTTPException

    from flowgate.workspace.document.core import routes as _documents

    try:
        _documents._reject_if_group_disposed(doc)
    except HTTPException as exc:
        reason = exc.detail.get("code") if isinstance(exc.detail, dict) else "group_disposed"
        raise RequestError(409, "attachment_target_not_mutable", "the target document cannot be changed now",
                           reason=reason)


def _ai_active(group_id: str) -> bool:
    try:
        from flowgate.ai.invoke import service as ai_invoke_service

        return bool((ai_invoke_service.get_active_status(group_id) or {}).get("active"))
    except Exception:
        return True       # unknown: be careful, refuse the overwrite (keep both stays possible)


def _target_check(row: dict, expected_doc_id: str) -> TargetView:
    if row["target_node_key"] == "__flow__":
        _assert_flow_open(row["target_flow_id"])
        doc = _load_doc(expected_doc_id)
        if doc.get("group_id") != row["target_flow_id"] or doc.get("project_id") != row["project_id"]:
            raise RequestError(409, "attachment_target_changed", "The attachment belongs to another Flow")
        return resolve_card(row["target_flow_id"], "__flow__")
    view = resolve_card(row["target_flow_id"], row["target_node_key"])
    if not view.exists:
        raise RequestError(409, "attachment_target_unavailable", "the target card is no longer on the Flow",
                           expected_doc_id=expected_doc_id)
    if not view.doc_id:
        raise RequestError(409, "attachment_target_document_missing", "the target card has no document now",
                           expected_doc_id=expected_doc_id)
    if view.doc_id != expected_doc_id:
        raise RequestError(409, "attachment_target_changed",
                           "the card's document changed; check the new target and approve again",
                           expected_doc_id=expected_doc_id, current_doc_id=view.doc_id, current_title=view.title)
    return view


def _decision_input(body: Any) -> tuple[str, Optional[str], str, Optional[str]]:
    if not isinstance(body, dict):
        raise RequestError(422, "attachment_request_invalid", "the body must be an object")
    unknown = set(body) - {"decision", "expected_doc_id", "conflict", "expected_existing_sha256"}
    if unknown:
        raise RequestError(422, "attachment_request_invalid", f"unknown field: {sorted(unknown)[0]}")
    decision = body.get("decision")
    if decision not in DECISIONS:
        raise RequestError(422, "attachment_request_invalid_decision", "decision must be approve or reject")
    expected = body.get("expected_doc_id")
    conflict = body.get("conflict") or "keep_both"
    if conflict not in CONFLICT_MODES:
        raise RequestError(422, "attachment_request_invalid", "conflict must be keep_both or overwrite")
    existing_sha = body.get("expected_existing_sha256")
    if decision == "approve":
        if not isinstance(expected, str) or not expected:
            raise RequestError(422, "attachment_request_invalid", "expected_doc_id is required to approve")
        if conflict == "overwrite" and (not isinstance(existing_sha, str) or len(existing_sha) != 64):
            raise RequestError(422, "attachment_request_invalid",
                               "expected_existing_sha256 is required to overwrite")
    return decision, expected, conflict, existing_sha


def decide(request_id: str, user: dict, body: Any) -> dict:
    """A person's approve / reject. Any user with ``project.document.update`` on the project may
    decide, whichever screen mode they are in and whoever started the run."""
    decision, expected_doc_id, conflict, existing_sha = _decision_input(body)
    row = get_row(request_id)
    require_permission(user, "project.document.update", row["project_id"])
    if row["status"] != db.STATUS_PENDING:
        raise RequestError(409, "attachment_request_already_decided", f"the request is {row['status']}",
                           current_status=row["status"])
    actor = _user_id(user)
    if decision == "reject":
        updated = db.transition(request_id, (db.STATUS_PENDING,), db.STATUS_REJECTED,
                                decided_by=actor, decided_at=now_iso())
        if updated is None:
            current = db.get(request_id) or {}
            raise RequestError(409, "attachment_request_already_decided", f"the request is {current.get('status')}",
                               current_status=current.get("status"))
        _remove_staging(row["project_id"], request_id)
        _emit(updated)
        return updated
    return _approve(row, actor, expected_doc_id, conflict, existing_sha)


# ── bulk decision (approve all / reject all / the selected ones) ─────────────
#
# One call, one result per request: the screen never loops over single decisions, so a
# partial failure cannot leave it guessing. Every item goes through ``decide`` (permission,
# CAS, target re-check, document guard) exactly as a single decision does. A bulk approval
# is always "keep both" and never decides what needs a person's look: a same-name attachment
# on the target, or a target that changed, is skipped and left pending for its own row.

BULK_MAX_ITEMS = 100
BULK_SKIP_CODES = frozenset({
    "attachment_name_conflict",
    "attachment_target_changed",
    "attachment_target_unavailable",
    "attachment_target_document_missing",
    "attachment_request_already_decided",
})


def _bulk_input(body: Any) -> tuple[str, list[tuple[str, Optional[str]]]]:
    if not isinstance(body, dict):
        raise RequestError(422, "attachment_request_invalid", "the body must be an object")
    unknown = set(body) - {"decision", "items"}
    if unknown:
        raise RequestError(422, "attachment_request_invalid", f"unknown field: {sorted(unknown)[0]}")
    decision = body.get("decision")
    if decision not in DECISIONS:
        raise RequestError(422, "attachment_request_invalid_decision", "decision must be approve or reject")
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise RequestError(422, "attachment_request_invalid", "items must be a non-empty list")
    if len(items) > BULK_MAX_ITEMS:
        raise RequestError(422, "attachment_request_too_many", f"at most {BULK_MAX_ITEMS} requests at once",
                           max_items=BULK_MAX_ITEMS)
    out: list[tuple[str, Optional[str]]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {"request_id", "expected_doc_id"}:
            raise RequestError(422, "attachment_request_invalid", "each item is {request_id, expected_doc_id}")
        request_id = item.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise RequestError(422, "attachment_request_invalid", "request_id is required")
        expected = item.get("expected_doc_id")
        if decision == "approve" and (not isinstance(expected, str) or not expected):
            raise RequestError(422, "attachment_request_invalid", "expected_doc_id is required to approve")
        if request_id in seen:
            continue
        seen.add(request_id)
        out.append((request_id, expected if isinstance(expected, str) else None))
    return decision, out


def _same_name_on(doc_id: str, filename: str) -> Optional[str]:
    from flowgate.workspace.document.attachments.registry import registry_list

    folded = (filename or "").casefold()
    for existing in registry_list(doc_id):
        name = existing.get("filename") or ""
        if name.casefold() == folded:
            return name
    return None


def _bulk_one(request_id: str, user: dict, decision: str, expected_doc_id: Optional[str]) -> dict:
    if decision == "approve":
        row = get_row(request_id)
        require_permission(user, "project.document.update", row["project_id"])
        existing = _same_name_on(expected_doc_id, row.get("filename") or "") if row["status"] == db.STATUS_PENDING else None
        if existing:
            raise RequestError(409, "attachment_name_conflict",
                               "a same-name attachment exists; choose keep both or overwrite on its own row",
                               existing_filename=existing)
        return decide(request_id, user, {"decision": "approve", "expected_doc_id": expected_doc_id,
                                         "conflict": "keep_both"})
    return decide(request_id, user, {"decision": "reject"})


def decide_many(user: dict, body: Any) -> dict:
    """Approve or reject several requests in one call; never all-or-nothing. Each result is
    ``done`` (with the request), ``skipped`` (left pending for a person's own look, or already
    decided) or ``failed`` (with the refusal)."""
    decision, items = _bulk_input(body)
    results: list[dict] = []
    for request_id, expected_doc_id in items:
        try:
            updated = _bulk_one(request_id, user, decision, expected_doc_id)
            results.append({"request_id": request_id, "outcome": "done", "request": public(updated)})
        except RequestError as exc:
            outcome = "skipped" if exc.code in BULK_SKIP_CODES else "failed"
            results.append({"request_id": request_id, "outcome": outcome, "status": exc.status, **exc.body()})
        except Exception:
            logger.error("attachment request bulk decision failed: %s", request_id, exc_info=True)
            results.append({"request_id": request_id, "outcome": "failed", "status": 500,
                            **RequestError(500, "attachment_request_decision_failed",
                                           "the result of this request could not be confirmed").body()})
    counts = {key: sum(1 for r in results if r["outcome"] == key) for key in ("done", "skipped", "failed")}
    return {"ok": True, "decision": decision, "results": results, "counts": counts}


def _approve(row: dict, actor: Optional[str], expected_doc_id: str, conflict: str,
             existing_sha: Optional[str]) -> dict:
    from flowgate.workspace.document.attachments.locator import resolve_attach_dir

    request_id = row["request_id"]
    if row.get("target_node_key") == "__flow__":
        _target_check(row, expected_doc_id)
        if conflict == "overwrite":
            from flowgate.workspace.document.attachments.flow import rows as flow_rows
            existing = next((r for r in flow_rows(row["target_flow_id"])
                             if r["display_name"] == row["filename"]), None)
            if not existing or existing["content_sha256"] != existing_sha:
                raise RequestError(409, "attachment_existing_changed", "The file changed; check it again")
            expected_doc_id = existing["doc_id"]
            row = {**row, "filename": existing["filename"]}
        else:
            expected_doc_id = resolve_card(row["target_flow_id"], "__flow__").doc_id
    # ① Pre-checks outside the guard (cheap refusals; everything is checked again inside it).
    doc = _load_doc(expected_doc_id)
    if doc.get("group_id") != row["target_flow_id"] or doc.get("project_id") != row["project_id"]:
        raise RequestError(409, "attachment_target_changed", "that document is not on the target card's Flow",
                           expected_doc_id=expected_doc_id)
    _assert_doc_mutable(doc)
    _target_check(row, expected_doc_id)
    if conflict == "overwrite":
        _check_overwrite_target(expected_doc_id, row["filename"], existing_sha)
    blob = staged_file(row)
    if not blob.is_file():
        raise RequestError(410, "attachment_request_file_missing", "the staged file is gone")

    # ② This decider owns the request from here on (CAS); the loser gets 409.
    temp_name = f".aur-{request_id}.part"
    claimed = db.transition(request_id, (db.STATUS_PENDING,), db.STATUS_APPROVING,
                            decided_by=actor, decided_at=now_iso(), decision=conflict,
                            final_doc_id=expected_doc_id, approve_phase="copying",
                            approve_temp_name=temp_name, error_code=None)
    if claimed is None:
        current = db.get(request_id) or {}
        raise RequestError(409, "attachment_request_already_decided", f"the request is {current.get('status')}",
                           current_status=current.get("status"))
    _emit(claimed)

    temp_path: Optional[Path] = None
    temp_identity = None
    placed: dict = {}
    try:
        # ③ Copy into the document's room under a temporary name, re-verifying the bytes.
        room = resolve_attach_dir(doc)
        room.mkdir(parents=True, exist_ok=True)
        temp_path = room / temp_name
        temp_identity = _copy_verified(blob, temp_path, row["content_sha256"], int(row["size"]))

        # ④ Commit under the document guard an R<->B conversion holds.
        updated = _commit_approval(row, actor, expected_doc_id, conflict, existing_sha, room, temp_path,
                                   temp_identity, placed)
    except BaseException as exc:
        _undo_files(row, temp_path, temp_identity, placed)
        reverted = db.transition(request_id, (db.STATUS_APPROVING,), db.STATUS_PENDING,
                                 decided_by=None, decided_at=None, decision=None, final_doc_id=None,
                                 approve_phase=None, approve_temp_name=None,
                                 error_code=getattr(exc, "code", None) or "attachment_request_approve_failed")
        _emit(reverted)
        if isinstance(exc, (RequestError, AttachmentError)):
            raise
        if isinstance(exc, PermissionError):
            raise RequestError(409, "attachment_file_busy",
                               "the existing file is in use (for example being downloaded); try again") from exc
        logger.error("attachment request approve failed: %s", request_id, exc_info=True)
        raise RequestError(500, "attachment_request_approve_failed",
                           "the attachment could not be registered; nothing was changed") from exc

    # ⑤ The staged copy is no longer needed (an overwrite's backup of the previous file stays).
    _remove_staging(row["project_id"], request_id, keep_backup=True)
    _emit(updated)
    return updated


def _check_overwrite_target(doc_id: str, filename: str, existing_sha: Optional[str]) -> dict:
    from flowgate.workspace.document.attachments.registry import registry_get, registry_list

    if filename.startswith(RESERVED_PREFIX):
        raise RequestError(409, "attachment_overwrite_refused", "reserved attachments cannot be overwritten")
    existing = registry_get(doc_id, filename)
    if existing is None:
        folded = filename.casefold()
        other = next((r for r in registry_list(doc_id) if (r.get("filename") or "").casefold() == folded), None)
        if other is not None:
            raise RequestError(409, "attachment_overwrite_case_mismatch",
                               "only the letter case differs from the existing name; keep both instead",
                               existing_filename=other.get("filename"))
        raise RequestError(409, "attachment_existing_changed",
                           "there is no attachment with that name any more; keep both instead")
    if existing.get("content_sha256") != existing_sha:
        raise RequestError(409, "attachment_existing_changed",
                           "the existing attachment changed since you looked; check it again",
                           current_sha256=existing.get("content_sha256"))
    return existing


def _copy_verified(src: Path, dest: Path, expected_sha: str, expected_size: int) -> tuple:
    from flowgate.infra.storage.files import file_identity

    digest = hashlib.sha256()
    size = 0
    fd = os.open(str(dest), os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY)
    try:
        with open(src, "rb") as fh:
            while True:
                chunk = fh.read(ATTACH_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
                os.write(fd, chunk)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    os.close(fd)
    if digest.hexdigest() != expected_sha or size != expected_size:
        try:
            dest.unlink()
        except OSError:
            pass
        raise RequestError(409, "attachment_request_file_changed",
                           "the staged file does not match what was requested; reject it")
    return file_identity(dest)


def _commit_approval(row: dict, actor: Optional[str], expected_doc_id: str, conflict: str,
                     existing_sha: Optional[str], room: Path, temp_path: Path, temp_identity, placed: dict) -> dict:
    from flowgate.infra.db.connection import get_store
    from flowgate.flow.graph.canvas.flow_guard import GuardNotHeld, run_in_document_guard
    from flowgate.infra.storage import paths as storage_paths
    from flowgate.infra.storage.files import file_identity

    from flowgate.workspace.document.attachments.locator import resolve_attach_dir, resolve_registered_attachment
    from flowgate.workspace.document.attachments.naming import resolve_unique_name
    from flowgate.workspace.document.attachments.registry import registry_count, registry_has, registry_insert, registry_replace

    store = get_store()
    request_id = row["request_id"]
    project_id = row["project_id"]
    uploaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def body() -> dict:
        fresh = _load_doc(expected_doc_id)
        _assert_doc_mutable(fresh)
        if resolve_attach_dir(fresh).resolve(strict=False) != room.resolve(strict=False):
            raise RequestError(409, "attachment_target_changed", "the document's attachment folder changed",
                               expected_doc_id=expected_doc_id)
        _target_check(row, expected_doc_id)
        current = db.get(request_id) or {}
        if current.get("status") != db.STATUS_APPROVING or current.get("decided_by") != actor:
            raise RequestError(409, "attachment_request_already_decided", "the request changed meanwhile")
        policy = request_settings.effective(project_id)
        fields: dict = {"approve_phase": None, "approve_temp_name": None, "error_code": None}
        if conflict == "keep_both":
            limit = min(int(policy["max_attachments_per_doc"]), ATTACH_MAX_COUNT_PER_DOC)
            if registry_count(expected_doc_id, without_evidence=True) >= limit:
                raise RequestError(409, "attachment_doc_full",
                                   f"the document already holds {limit} attachments", limit=limit)
            proposed_name = row["filename"]
            if row.get("target_node_key") == "__flow__":
                from flowgate.workspace.document.attachments.flow import rows as flow_rows, unique_name
                current_files = flow_rows(row["target_flow_id"])
                if sum(1 for r in current_files if not r.get("test_evidence")) >= limit:
                    raise RequestError(409, "attachment_doc_full", "The Flow attachment limit was reached")
                proposed_name = unique_name(proposed_name, {r["display_name"].casefold() for r in current_files})
            final_name, fd = resolve_unique_name(room, expected_doc_id, proposed_name, set(), registry_has)
            os.close(fd)
            final_path = room / final_name
            placed["final_path"] = final_path
            placed["placeholder"] = file_identity(final_path)
            os.replace(temp_path, final_path)          # same directory: atomic
            placed["final_identity"] = temp_identity
            placed["placeholder"] = None
            registry_insert(
                doc_id=expected_doc_id, original_filename=row["original_filename"], filename=final_name,
                file_path=storage_paths.to_storage_relative(final_path, project_id), size=int(row["size"]),
                content_type=row["content_type"], content_sha256=row["content_sha256"], uploaded_by=actor,
                uploaded_at=uploaded_at, store=store,
            )
            fields["final_filename"] = final_name
        else:
            existing = _check_overwrite_target(expected_doc_id, row["filename"], existing_sha)
            _reg, existing_path = resolve_registered_attachment(fresh, existing["filename"])
            backup = staging_dir(project_id, request_id) / BACKUP_NAME
            backup.parent.mkdir(parents=True, exist_ok=True)
            if backup.exists():
                backup.unlink()
            sha_before, _size = _copy_plain(existing_path, backup)
            if sha_before != existing.get("content_sha256"):
                raise RequestError(409, "attachment_existing_changed",
                                   "the existing attachment's file does not match its record; nothing was changed")
            placed["backup"] = backup
            placed["existing_path"] = existing_path
            os.replace(temp_path, existing_path)       # same directory: atomic
            placed["replaced"] = True
            changed = registry_replace(
                doc_id=expected_doc_id, filename=existing["filename"], expected_sha256=existing_sha,
                original_filename=row["original_filename"], size=int(row["size"]),
                content_type=row["content_type"], content_sha256=row["content_sha256"],
                uploaded_by=actor, uploaded_at=uploaded_at, store=store,
            )
            if changed != 1:
                raise RequestError(409, "attachment_existing_changed", "the existing attachment changed meanwhile")
            fields["final_filename"] = existing["filename"]
            fields["backup_path"] = storage_paths.to_storage_relative(backup, project_id)
            fields["backup_expires_at"] = _later(int(policy["backup_retention_days"]))
        done = db.transition(request_id, (db.STATUS_APPROVING,), db.STATUS_APPROVED, **fields)
        if done is None:
            raise RequestError(409, "attachment_request_already_decided", "the request changed meanwhile")
        return done

    try:
        return run_in_document_guard(expected_doc_id, body)
    except GuardNotHeld as exc:
        raise RequestError(500, "attachment_request_approve_failed", "the document guard could not be taken") from exc


def _undo_files(row: dict, temp_path: Optional[Path], temp_identity, placed: dict) -> None:
    """Best effort, after a failed approval: never leaves a half-registered file behind."""
    from flowgate.infra.storage.files import is_same_file_as

    try:
        if placed.get("replaced") and placed.get("backup") and placed.get("existing_path"):
            _restore_backup(placed["backup"], placed["existing_path"])
            placed["backup"].unlink()
        elif placed.get("backup") and Path(placed["backup"]).exists():
            Path(placed["backup"]).unlink()
    except Exception:
        logger.error("attachment overwrite restore failed for %s", row["request_id"], exc_info=True)
    try:
        final_path = placed.get("final_path")
        if final_path is not None:
            identity = placed.get("final_identity") or placed.get("placeholder")
            if identity is not None and is_same_file_as(final_path, identity):
                Path(final_path).unlink()
    except OSError:
        logger.warning("attachment approve cleanup failed", exc_info=True)
    try:
        if temp_path is not None and temp_identity is not None and is_same_file_as(temp_path, temp_identity):
            temp_path.unlink()
    except OSError:
        pass


# ── retention, recovery, orphan cleanup ─────────────────────────────────────

def sweep_all() -> dict:
    with _sweep_lock:
        expired = expire_due()
        try:
            from flowgate.delivery.verify.runs import delete_requests as evidence_delete_requests

            evidence_delete_requests.sweep()
        except Exception:
            logger.warning("evidence delete request sweep failed", exc_info=True)
        orphans = 0
        try:
            from flowgate.workspace.project.repository import projects as db_projects

            for project in db_projects.list_projects():
                try:
                    orphans += sweep_orphans(project["project_id"])
                except Exception:
                    logger.warning("attachment request orphan sweep failed for %s",
                                   project.get("project_id"), exc_info=True)
        except Exception:
            logger.warning("attachment request orphan sweep failed", exc_info=True)
        from flowgate.workspace.conversation.media.image import sweep_expired
        images_expired = sweep_expired()
        from flowgate.workspace.conversation.media.text import sweep_expired as sweep_texts_expired
        sweep_texts_expired()
        from flowgate.workspace.conversation.media.audio import sweep_expired as sweep_audio_expired
        sweep_audio_expired()
        return {"expired": expired, "orphans": orphans, "message_images_expired": images_expired}


_sweeper: Optional[threading.Thread] = None


def start_background(interval_sec: float = SWEEP_INTERVAL_SEC, *, force: bool = False) -> Optional[threading.Thread]:
    """Recovery once, then the retention sweep on a daemon thread (never blocks startup).
    Not started under the test runner (``TESTING=1``) unless ``force``: suites call the
    functions themselves on their own stores."""
    global _sweeper
    if os.environ.get("TESTING") == "1" and not force:
        return None
    if _sweeper is not None and _sweeper.is_alive():
        return _sweeper

    def loop() -> None:
        try:
            recover()
        except Exception:
            logger.warning("attachment request recovery failed", exc_info=True)
        while True:
            try:
                sweep_all()
            except Exception:
                logger.warning("attachment request sweep failed", exc_info=True)
            time.sleep(interval_sec)

    _sweeper = threading.Thread(target=loop, name="attachment-request-sweep", daemon=True)
    _sweeper.start()
    return _sweeper
