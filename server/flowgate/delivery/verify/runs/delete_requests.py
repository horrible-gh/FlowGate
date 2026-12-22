"""Chat AI evidence delete requests: the chat AI lists test evidence files to delete, a person decides in the chat.

    chat AI --{items: [{ts_doc_id, key}], note}--> create: one pending row per file, nothing changes yet
    person (chat approval box) --delete--> evidence.remove(doc, key, person): the file goes as that person deletes it
                               --reject--> the file stays

The chat AI never deletes a file itself (its direct DELETE stays 403 ``chat_evidence_delete_forbidden``). A file the
report uses is never deleted: ``evidence.remove`` refuses it and the request ends ``skipped``. A request no one
decides ends ``expired`` after the attachment requests' ``request_retention_days``; a decision after that time ends it
``expired`` too, before the sweep reaches it.

A request names one file: its key and the bytes (``content_sha256``) the chat AI saw. A later file uploaded under the
same name is another file; approving the old request ends it ``skipped`` (``evidence_not_found``) and keeps that file.
An approved delete is ``deleting`` until the file is gone and the scenario's report is rebuilt. A process that stops in
between, or a report rebuild that fails, leaves it ``deleting``: deciding ``delete`` again, or the background sweep
(``recover_deleting``), finishes it.

A bulk decision (``decide_many``) answers once the requests are taken in; a thread carries them out one by one. Its
progress and result are stored per chat block (``chat_groups``' ``bulk``), readable from every server process. One
caller carries out a request at a time (``_claim``, stored too): a bulk call, a person's decision and the sweep of any
process never run the same request at once.

Callers in higher layers hand in what this layer does not read itself: the chat run (``requester``), the card name of
a scenario and the anchor of a run's block in the chat.
"""
from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from flowgate.infra.db.connection import now_iso
from flowgate.delivery.verify.repository import evidence_delete_requests as db
from flowgate.delivery.verify.runs import evidence

logger = logging.getLogger(__name__)

ID_PREFIX = "edr_"
EVENT = "evidence_delete_request_updated"
NOTE_MAX_CHARS = 500
MAX_ITEMS = 100
BULK_MAX_ITEMS = 500  # a whole block: the chat's list reads at most 500 requests (db.list_for_source_doc)
DECISIONS = ("delete", "reject")
READ = "project.document.read"
UPDATE = "project.document.update"
MESSAGE = ("Stored and waiting for a person's approval in the chat; nothing is deleted until a person approves it. "
           "Do not wait for the decision and do not send the same files again: continue your work. "
           "Mention the request in your reply.")
_TEXT_SUFFIXES = (".csv", ".json", ".txt", ".log")
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
_JST = timezone(timedelta(hours=9))
RESUME_GRACE = timedelta(minutes=10)
REBUILD_FAILED = "evidence_report_rebuild_failed"


class DeleteRequestError(Exception):
    """One refused operation: HTTP status + stable code + message (+ details)."""

    def __init__(self, status: int, code: str, message: Optional[str] = None, **details: Any):
        super().__init__(message or code)
        self.status = int(status)
        self.code = code
        self.message = message or code
        self.details = {k: v for k, v in details.items() if v is not None}

    def body(self) -> dict:
        error = {"code": self.code, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"ok": False, "error": error}


def _valid_id(request_id: Any) -> bool:
    return (isinstance(request_id, str) and request_id.startswith(ID_PREFIX)
            and len(request_id) == len(ID_PREFIX) + 24
            and all(ch in "0123456789abcdef" for ch in request_id[len(ID_PREFIX):]))


def _user_id(user: Optional[dict]) -> Optional[str]:
    return (user or {}).get("user_id") or (user or {}).get("id")


def require_permission(user: Optional[dict], permission: str, project_id: Optional[str]) -> None:
    from flowgate.account.identity.rbac import access

    if not user or not access.can(user, project_id, permission):
        raise DeleteRequestError(403, "evidence_delete_request_forbidden",
                                 f"{permission} is required on this project", permission=permission)


def _emit(row: Optional[dict]) -> None:
    """Invalidation signal for screens (never an authoritative payload), sent after every status change; a test
    scenario's evidence row follows its request here (``_settle``)."""
    if not row:
        return
    _settle(row)
    try:
        from flowgate.delivery.gate.merge import review as git_service

        git_service._emit(EVENT, row["project_id"], row["group_id"], {
            "project_id": row["project_id"], "group_id": row["group_id"], "doc_id": row.get("source_doc_id"),
            "ts_doc_id": row.get("ts_doc_id"), "request_id": row["request_id"], "status": row["status"],
            "ai_run_id": row.get("ai_run_id"),
        })
    except Exception:
        logger.debug("evidence delete request event failed", exc_info=True)


def _settle(row: dict) -> None:
    """A test scenario evidence file whose request ended without deleting it (rejected, expired, skipped, failed)
    is ``active`` again. A file that is gone was already marked ``deleted`` by the attachment delete
    (``attachments.flow.remove``)."""
    if row.get("status") in db.OPEN_STATUSES or row.get("status") == db.STATUS_DELETED:
        return
    try:
        from flowgate.delivery.verify.repository import scenario_store
        scenario = scenario_store.get_scenario_by_anchor(row.get("ts_doc_id") or "")
        if scenario is None:
            return
        attachment = evidence.flow_file(row.get("group_id"), str(row.get("evidence_key") or ""))
        if attachment is None or attachment.get("content_sha256") != row.get("content_sha256"):
            return
        if scenario_store.set_attachment_evidence_state(attachment["id"], ("delete_requested",), "active"):
            scenario_store.bump_change_seq(scenario["scenario_id"])
    except Exception:  # noqa: BLE001 -- the request's own status stays right; the evidence row is shown as asked
        logger.warning("scenario evidence state not settled for %s", row.get("request_id"), exc_info=True)


def ask_for_scenario_evidence(doc: dict, key: str, attachment: dict, *, requested_by: Optional[str],
                              card_name: Optional[str], case_label: Optional[str], kind: Optional[str],
                              retention_days: int, chat_doc_id: Optional[str] = None,
                              chat_head_seq: Optional[int] = None) -> dict:
    """A person's request to delete one evidence file of a test scenario: the same pending request a chat AI's is
    (one per file and bytes, decided by a person, ``decide``), named by the scenario's anchor document (``ts_doc_id``)
    and the file's attachment key. Its approval box is shown in the chat ``chat_doc_id``, after the turn
    ``chat_head_seq``; a Flow without a chat keeps it on the anchor document, which no chat shows. A file already
    waiting for a decision gives back that request."""
    now = now_iso()
    existing = db.find_pending(doc["doc_id"], key, attachment.get("content_sha256"))
    if existing is not None and str(existing.get("expires_at") or "") <= now:
        _expire(existing, now)
        existing = None
    if existing is not None:
        return public(existing)
    expires_at = (datetime.now(_JST) + timedelta(days=int(retention_days))).isoformat(timespec="seconds")
    stored, created = db.create_pending(
        request_id=f"{ID_PREFIX}{uuid.uuid4().hex[:24]}", project_id=doc.get("project_id"),
        group_id=doc.get("group_id"), source_doc_id=chat_doc_id or doc["doc_id"], requested_by=requested_by,
        run_start_seq=chat_head_seq if chat_doc_id else None, ts_doc_id=doc["doc_id"],
        card_name=card_name, case_id=case_label, kind=kind, evidence_key=key, filename=attachment.get("filename"),
        size=attachment.get("size"), content_type=attachment.get("content_type"),
        content_sha256=attachment.get("content_sha256"), expires_at=expires_at)
    if created:
        _emit(stored)
    return public(stored)


# ── rows as the screen reads them ───────────────────────────────────────────

def _preview_kind(filename: Optional[str]) -> Optional[str]:
    suffix = Path(filename or "").suffix.lower()
    if suffix in _TEXT_SUFFIXES:
        return "text"
    if suffix in _IMAGE_SUFFIXES:
        return "image"
    return None


def _report_keys(ts_doc_id: str, cache: dict):
    """The keys the scenario's report lists (an empty set when no result is recorded), None when unreadable."""
    if ts_doc_id not in cache:
        doc = evidence.scenario(ts_doc_id)
        try:
            report = evidence.report_files(doc, strict=True) if doc else None
            cache[ts_doc_id] = report["keys"] if report else set()
        except evidence.ReportUnreadable:
            cache[ts_doc_id] = None
    return cache[ts_doc_id]


def public(row: dict, reports: Optional[dict] = None) -> dict:
    keys = _report_keys(row["ts_doc_id"], reports if reports is not None else {})
    return {
        "request_id": row["request_id"], "status": row.get("status"), "project_id": row.get("project_id"),
        "flow_id": row.get("group_id"), "source_doc_id": row.get("source_doc_id"), "ai_run_id": row.get("ai_run_id"),
        "provider_name": row.get("provider_name"), "note": row.get("note"),
        "ts_doc_id": row.get("ts_doc_id"), "card_name": row.get("card_name"), "case_id": row.get("case_id"),
        "attempt": row.get("attempt"), "kind": row.get("kind"), "key": row.get("evidence_key"),
        "filename": row.get("filename"), "size": int(row.get("size") or 0), "content_type": row.get("content_type"),
        "preview": _preview_kind(row.get("filename")),
        "in_report": None if keys is None else row.get("evidence_key") in keys,
        "result_code": row.get("result_code"), "decided_by": row.get("decided_by"),
        "decided_at": row.get("decided_at"), "expires_at": row.get("expires_at"),
        "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
    }


# ── the chat AI's request ────────────────────────────────────────────────────

def _items(body: Any) -> tuple[list[tuple[str, str]], Optional[str]]:
    if not isinstance(body, dict):
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "the body must be an object")
    unknown = set(body) - {"items", "note"}
    if unknown:
        raise DeleteRequestError(422, "evidence_delete_request_invalid", f"unknown field: {sorted(unknown)[0]}")
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "items must be a non-empty list")
    if len(items) > MAX_ITEMS:
        raise DeleteRequestError(422, "evidence_delete_request_too_many", f"at most {MAX_ITEMS} files at once",
                                 max_items=MAX_ITEMS)
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "note must be text")
    if note and len(note) > NOTE_MAX_CHARS:
        raise DeleteRequestError(422, "evidence_delete_request_note_too_long",
                                 f"note is at most {NOTE_MAX_CHARS} characters", max_chars=NOTE_MAX_CHARS)
    out: list[tuple[str, str]] = []
    for item in items:
        if (not isinstance(item, dict) or set(item) - {"ts_doc_id", "key"}
                or not isinstance(item.get("ts_doc_id"), str) or not item.get("ts_doc_id")
                or not isinstance(item.get("key"), str) or not item.get("key")):
            raise DeleteRequestError(422, "evidence_delete_request_invalid", "each item is {ts_doc_id, key}")
        pair = (item["ts_doc_id"], item["key"])
        if pair not in out:
            out.append(pair)
    return out, (note or None)


def _expire(row: dict, now: str) -> Optional[dict]:
    """A pending request past its retention ends ``expired`` (None when it is no longer pending or not yet due)."""
    updated = db.transition(row["request_id"], (db.STATUS_PENDING,), db.STATUS_EXPIRED, due_at=now,
                            result_code="evidence_delete_request_expired")
    _emit(updated)
    return updated


def _evidence_files(doc: dict) -> dict[str, dict]:
    """The evidence files of a scenario by attachment key: a TS's own, and those of the test card scenario it anchors.
    A file of the latter is tagged with its case's id: the request shows the case's label."""
    from flowgate.delivery.verify.repository import scenario_store

    files = {row["key"]: row for row in evidence.tagged(doc)}
    labels: dict[str, str] = {}
    for row in evidence.scenario_tagged(doc):
        tag = row["test_evidence"]
        case_id = str(tag.get("case_id") or "")
        if case_id not in labels:
            labels[case_id] = (scenario_store.get_case(case_id) or {}).get("case_label") or case_id
        files[row["key"]] = {**row, "test_evidence": {**tag, "case_id": labels[case_id]}}
    return files


def _named_file(files: dict[str, dict], key: str) -> Optional[dict]:
    """The file a request names: by its attachment key, or by the ``evidence_id`` the scenario API lists."""
    if key in files:
        return files[key]
    from flowgate.delivery.verify.repository import scenario_store

    kept = scenario_store.get_evidence(key)
    if kept is None:
        return None
    return next((row for row in files.values() if row["id"] == kept["attachment_id"]), None)


def _mark_asked(attachment: dict) -> None:
    """A test scenario's evidence waits as ``delete_requested`` while its request is open (``_settle`` puts it back)."""
    from flowgate.delivery.verify.repository import scenario_store

    scenario_id = attachment["test_evidence"].get("scenario_id")
    if scenario_id and scenario_store.set_attachment_evidence_state(attachment["id"], ("active",), "delete_requested"):
        scenario_store.bump_change_seq(scenario_id)


def create(requester: dict, body: Any, *, retention_days: int,
           card_name: Callable[[dict], Optional[str]]) -> dict:
    """Store one pending request per file the chat AI named and answer at once.

    ``requester``: ``project_id``, ``flow_id`` (the chat's Flow), ``source_doc_id`` (its CH), ``ai_run_id``,
    ``token_id``, ``requested_by``, ``provider_name``, ``run_start_seq``. A scenario outside the chat's Flow is
    refused ``evidence_scope_forbidden``, a key that is not that scenario's evidence ``evidence_not_found``. A test
    card's evidence is named by the scenario's anchor document (``_evidence_files``, ``_named_file``). A file
    that already waits for a decision gives back its pending request instead of a new one: the database keeps one
    pending row per file (``db.create_pending``), also when two server processes ask at the same moment. A pending
    request past its retention is ended ``expired`` first and a new one is stored."""
    pairs, note = _items(body)
    now = now_iso()
    expires_at = (datetime.now(_JST) + timedelta(days=int(retention_days))).isoformat(timespec="seconds")
    docs: dict[str, Optional[dict]] = {}
    files: dict[str, dict] = {}
    rows: list[dict] = []
    refused: list[dict] = []
    for ts_doc_id, key in pairs:
        if ts_doc_id not in docs:
            doc = evidence.scenario(ts_doc_id)
            docs[ts_doc_id] = doc if doc and doc.get("group_id") == requester.get("flow_id") else None
            if docs[ts_doc_id]:
                files[ts_doc_id] = _evidence_files(doc)
        doc = docs[ts_doc_id]
        if doc is None:
            refused.append({"ts_doc_id": ts_doc_id, "key": key, "code": "evidence_scope_forbidden"})
            continue
        row = _named_file(files[ts_doc_id], key)
        if row is None:
            refused.append({"ts_doc_id": ts_doc_id, "key": key, "code": "evidence_not_found"})
            continue
        key = row["key"]
        existing = db.find_pending(ts_doc_id, key, row.get("content_sha256"))
        if existing is not None and str(existing.get("expires_at") or "") <= now:
            _expire(existing, now)
            existing = None
        tag = row["test_evidence"]
        stored, created = (existing, False) if existing is not None else db.create_pending(
            request_id=f"{ID_PREFIX}{uuid.uuid4().hex[:24]}", project_id=doc.get("project_id"),
            group_id=doc.get("group_id"), source_doc_id=requester.get("source_doc_id"),
            ai_run_id=requester.get("ai_run_id"), token_id=requester.get("token_id"),
            requested_by=requester.get("requested_by"), provider_name=requester.get("provider_name"),
            run_start_seq=requester.get("run_start_seq"), note=note, ts_doc_id=ts_doc_id,
            card_name=card_name(doc), case_id=tag.get("case_id"), attempt=tag.get("attempt"),
            kind=tag.get("kind"), evidence_key=key, filename=row.get("display_name") or row.get("filename"),
            size=row.get("size"), content_type=row.get("content_type"),
            content_sha256=row.get("content_sha256"), expires_at=expires_at)
        if stored["request_id"] not in {r["request_id"] for r in rows}:
            rows.append(stored)
        if created:
            _mark_asked(row)
            _emit(stored)
    reports: dict = {}
    return {"ok": True, "requests": [public(row, reports) for row in rows], "refused": refused, "message": MESSAGE}


# ── reads ────────────────────────────────────────────────────────────────────

def get_row(request_id: str) -> dict:
    row = db.get(request_id) if _valid_id(request_id) else None
    if row is None:
        raise DeleteRequestError(404, "evidence_delete_request_not_found", "evidence delete request not found")
    return row


def readable_row(request_id: str, user: dict) -> dict:
    row = get_row(request_id)
    require_permission(user, READ, row["project_id"])
    return row


def chat_groups(doc_id: str, place: Callable[[str, Optional[str], Optional[int]], tuple]) -> list[dict]:
    """The requests of one CH grouped by run, the shape of the attachment requests' chat blocks. ``place(doc_id,
    run_id, run_start_seq)`` gives a block's ``(anchor_seq, anchor_position, anchor_state)``."""
    groups: dict[str, dict] = {}
    for row in db.list_for_source_doc(doc_id):
        key = row.get("ai_run_id") or row["request_id"]
        groups.setdefault(key, {"run_id": row.get("ai_run_id"), "run_start_seq": row.get("run_start_seq"),
                                "rows": []})["rows"].append(row)
    reports: dict = {}
    bulks = {run["block_id"]: run for run in db.bulks_for_source_doc(doc_id)}
    stale = _ago(BULK_STALE)
    out = []
    for key, group in groups.items():
        seq, position, state = place(doc_id, group["run_id"], group["run_start_seq"])
        out.append({
            "id": key, "run_id": group["run_id"], "anchor_seq": seq, "anchor_position": position,
            "anchor_state": state, "created_at": group["rows"][0].get("created_at"),
            "pending": sum(1 for r in group["rows"] if r["status"] in db.OPEN_STATUSES),
            "requests": [public(r, reports) for r in group["rows"]],
            "bulk": _public_bulk(bulks.get(key), stale),
        })
    return out


def _file_call(row: dict, call: Callable[[dict, str], Any]):
    """``call(scenario, key)`` for the request's file; a refusal of the evidence routes keeps its status and code:
    the evidence route's ``HTTPException`` and the attachment service's ``AttachmentError`` (a registered file whose
    bytes are missing on disk is its 404) alike."""
    from fastapi import HTTPException

    doc = evidence.scenario(row["ts_doc_id"])
    if doc is None:
        raise DeleteRequestError(404, "evidence_not_found", "the evidence file is gone")
    try:
        return call(doc, row["evidence_key"])
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        code = str(detail.get("error") or "evidence_not_found")
        raise DeleteRequestError(exc.status_code, code, code)
    except evidence.AttachmentError as exc:
        raise DeleteRequestError(exc.status_code, exc.code, exc.message, **exc.details)


def preview(request_id: str, user: dict) -> dict:
    """The same value as the evidence preview of the file."""
    return _file_call(readable_row(request_id, user), evidence.preview)


def content(request_id: str, user: dict):
    """(path, response meta) of the file, served as the evidence download serves it."""
    return _file_call(readable_row(request_id, user), evidence.download)


# ── decisions ────────────────────────────────────────────────────────────────

def _decision(body: Any) -> str:
    if not isinstance(body, dict) or set(body) - {"decision"}:
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "the body is {decision}")
    decision = body.get("decision")
    if decision not in DECISIONS:
        raise DeleteRequestError(422, "evidence_delete_request_invalid_decision", "decision must be delete or reject")
    return decision


_GONE = ((404, "evidence_not_found"), (409, "ATTACHMENT_CHANGED"))


def _error_of(exc: Exception) -> tuple[Optional[int], Optional[str]]:
    detail = getattr(exc, "detail", None)
    code = (detail.get("error") if isinstance(detail, dict) else None) or getattr(exc, "code", None)
    return getattr(exc, "status_code", None) or getattr(exc, "status", None), code


def _outcome(exc: Exception) -> tuple[str, str]:
    """(status, result_code) of a delete that did not go through. The file the request names being gone -- deleted,
    or replaced by a later file of the same name (``ATTACHMENT_CHANGED``: the bytes changed under the delete) -- is
    ``skipped``/``evidence_not_found``."""
    status, code = _error_of(exc)
    if (status, code) == (409, "evidence_in_report"):
        return db.STATUS_SKIPPED, code
    if (status, code) in _GONE:
        return db.STATUS_SKIPPED, "evidence_not_found"
    return db.STATUS_FAILED, str(code or "evidence_delete_failed")


def _finish(row: dict, user: dict, *, resumed: bool, emit: bool = True) -> dict:
    """Carry out an approved delete (the row is ``deleting``) and store how it ended.

    Only the file the request names goes: ``evidence.remove_approved`` checks the key's current bytes against the
    request's ``content_sha256`` under the delete. The request ends ``deleted`` once the file is gone and the
    scenario's report was rebuilt; a failed rebuild keeps it ``deleting`` with ``evidence_report_rebuild_failed``.
    ``resumed``: the row was already ``deleting`` before this call (a stopped process or a failed rebuild); a file
    that is gone then is the approved delete having happened, so only the report is rebuilt. Running this again is
    safe: the delete is checked against the bytes and every status change is a CAS from ``deleting``. ``emit``:
    False when the caller signals the screens itself (a bulk run, after its counts moved)."""
    actor = {"user_id": _user_id(user), "is_admin": bool((user or {}).get("is_admin"))}
    doc = None
    try:
        doc = evidence.scenario(row["ts_doc_id"])
        if doc is None:
            status, code = db.STATUS_SKIPPED, "evidence_not_found"
        else:
            rebuilt = evidence.remove_approved(doc, row["evidence_key"], actor, row.get("content_sha256"))
            status, code = (db.STATUS_DELETED, None) if rebuilt else (db.STATUS_DELETING, REBUILD_FAILED)
    except Exception as exc:  # noqa: BLE001 -- every outcome is stored on the request
        status, code = _outcome(exc)
        if resumed and doc is not None and (status, code) == (db.STATUS_SKIPPED, "evidence_not_found"):
            status, code = ((db.STATUS_DELETED, None) if evidence.rebuild_report(doc)
                            else (db.STATUS_DELETING, REBUILD_FAILED))
        elif status == db.STATUS_FAILED:
            logger.warning("evidence delete request failed: %s", row["request_id"], exc_info=True)
    if code == REBUILD_FAILED:
        logger.warning("evidence delete request %s: the file is gone, the report was not rebuilt", row["request_id"])
    updated = db.transition(row["request_id"], (db.STATUS_DELETING,), status, result_code=code)
    if emit:
        _emit(updated)
    return updated or db.get(row["request_id"])


# ── who carries a request out now (every server process: db.claim) ─────────────

def _ago(delta: timedelta) -> str:
    return (datetime.now(_JST) - delta).isoformat(timespec="seconds")


def _claim(request_id: str, owner: str) -> bool:
    """Take the request for ``owner`` (one decision, one bulk call or one sweep). A holder that has not beaten for
    ``RESUME_GRACE`` stopped with its process and loses it."""
    return db.claim(request_id, owner, now_iso(), _ago(RESUME_GRACE))


def _release(request_id: str, owner: str) -> None:
    try:
        db.release(request_id, owner)
    except Exception:  # noqa: BLE001 -- a claim left behind goes stale after RESUME_GRACE
        logger.warning("evidence delete request claim release failed: %s", request_id, exc_info=True)


def _decide_pending(request_id: str, user: dict, target: str) -> dict:
    """``pending`` -> ``target`` (``deleting`` or ``rejected``) as ``user``'s decision. 409 when the request is past
    its retention (it ends ``expired`` here) or no longer pending."""
    now = now_iso()
    updated = db.transition(request_id, (db.STATUS_PENDING,), target, alive_at=now, decided_by=_user_id(user),
                            decided_at=now)
    if updated is not None:
        return updated
    current = db.get(request_id) or {}
    if current.get("status") == db.STATUS_PENDING and str(current.get("expires_at") or "") <= now:
        current = _expire(current, now) or db.get(request_id) or current
        raise DeleteRequestError(409, "evidence_delete_request_expired", "the request is past its retention",
                                 current_status=current.get("status"))
    raise DeleteRequestError(409, "evidence_delete_request_already_decided",
                             f"the request is {current.get('status')}", current_status=current.get("status"))


def decide(request_id: str, user: dict, body: Any) -> dict:
    """A person's delete / reject. Any user with ``project.document.update`` on the project may decide; the file is
    deleted with that person's permission. A request past its ``expires_at`` cannot be decided: it ends ``expired``
    here (409 ``evidence_delete_request_expired``) even before the sweep reaches it. ``delete`` on a request left
    ``deleting`` finishes that delete (``_finish``). A delete is refused 409 ``evidence_delete_request_busy`` while a
    bulk call or the sweep of any server process carries the request out."""
    decision = _decision(body)
    row = get_row(request_id)
    require_permission(user, UPDATE, row["project_id"])
    if decision == "reject":
        updated = _decide_pending(request_id, user, db.STATUS_REJECTED)
        _emit(updated)
        return updated
    owner = uuid.uuid4().hex
    if not _claim(request_id, owner):
        raise DeleteRequestError(409, "evidence_delete_request_busy", "the request is being carried out",
                                 current_status=row.get("status"))
    try:
        current = db.get(request_id) or row
        if current["status"] == db.STATUS_DELETING:
            return _finish(current, user, resumed=True)
        updated = _decide_pending(request_id, user, db.STATUS_DELETING)
        _emit(updated)
        return _finish(updated, user, resumed=False)
    finally:
        _release(request_id, owner)


# ── bulk decisions ───────────────────────────────────────────────────────────

def _bulk_items(body: Any) -> tuple[str, list[str]]:
    if not isinstance(body, dict) or set(body) - {"decision", "items"}:
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "the body is {decision, items}")
    decision = _decision({"decision": body.get("decision")})
    items = body.get("items")
    if not isinstance(items, list) or not items:
        raise DeleteRequestError(422, "evidence_delete_request_invalid", "items must be a non-empty list")
    if len(items) > BULK_MAX_ITEMS:
        raise DeleteRequestError(422, "evidence_delete_request_too_many", f"at most {BULK_MAX_ITEMS} requests at once",
                                 max_items=BULK_MAX_ITEMS)
    ids: list[str] = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"request_id"} or not isinstance(item["request_id"], str):
            raise DeleteRequestError(422, "evidence_delete_request_invalid", "each item is {request_id}")
        if item["request_id"] not in ids:
            ids.append(item["request_id"])
    return decision, ids


_BULK_OUTCOME = {db.STATUS_DELETED: "done", db.STATUS_REJECTED: "done", db.STATUS_SKIPPED: "skipped"}
_BULK_SKIPPED = ("evidence_delete_request_already_decided", "evidence_delete_request_expired")
_BULK_PUBLIC = ("bulk_id", "decision", "state", "total", "processed", "done", "skipped", "failed", "started_at",
                "finished_at")
BULK_THREAD = "evidence-delete-bulk-"
HEARTBEAT_SECONDS = 60
BULK_STALE = timedelta(minutes=3)  # a running bulk run that has not beaten for this long stopped with its process


def _block_id(row: dict) -> str:
    """The chat block a request is shown in (``chat_groups``)."""
    return row.get("ai_run_id") or row["request_id"]


def _public_bulk(run: Optional[dict], stale_before: str) -> Optional[dict]:
    """A block's latest bulk run as the screens read it: ``state`` running | finished | stopped (its process stopped;
    the deletes it left ``deleting`` are finished by ``recover_deleting``), ``total``, ``processed`` and the
    ``done`` / ``skipped`` / ``failed`` counts."""
    if not run:
        return None
    out = {key: run.get(key) for key in _BULK_PUBLIC}
    if out["state"] == "running" and str(run.get("heartbeat_at") or "") <= stale_before:
        out["state"] = "stopped"
    return out


def _count(run: dict, outcome: str) -> None:
    try:
        db.count_bulk(run["bulk_id"], outcome, now_iso())
    except Exception:  # noqa: BLE001 -- the count is a report; the requests' own statuses stay right
        logger.warning("evidence delete bulk count failed: %s", run["bulk_id"], exc_info=True)


def _signal(row: dict) -> None:
    """The screens of the row's chat read again (sent after the run's counts moved)."""
    try:
        _emit(db.get(row["request_id"]) or row)
    except Exception:  # noqa: BLE001
        logger.debug("evidence delete request bulk event failed", exc_info=True)


def _beat(owner: str, runs: list[dict], stop: threading.Event) -> None:
    """Keep a bulk call's claims and runs alive while it goes on (also through one long delete)."""
    while not stop.wait(HEARTBEAT_SECONDS):
        try:
            now = now_iso()
            db.touch_claims(owner, now)
            for run in runs:
                db.touch_bulk(run["bulk_id"], now)
        except Exception:  # noqa: BLE001 -- the next beat tries again
            logger.warning("evidence delete bulk heartbeat failed", exc_info=True)


def _take_in(row: dict, user: dict, now: str, owner: str) -> Optional[bool]:
    """Claim one request of a bulk delete and record the decision (``pending`` -> ``deleting``). ``resumed`` of the
    later ``_finish``, None when it is skipped (already decided, expired, or carried out elsewhere)."""
    request_id = row["request_id"]
    if not _claim(request_id, owner):
        return None
    try:
        current = db.get(request_id) or row
        if current["status"] == db.STATUS_DELETING:
            return True
        if db.transition(request_id, (db.STATUS_PENDING,), db.STATUS_DELETING, alive_at=now,
                         decided_by=_user_id(user), decided_at=now) is not None:
            return False
        current = db.get(request_id) or {}
        if current.get("status") == db.STATUS_PENDING and str(current.get("expires_at") or "") <= now:
            _expire(current, now)
    except BaseException:
        _release(request_id, owner)
        raise
    _release(request_id, owner)
    return None


def _carry_out_one(row: dict, user: dict, decision: str, resumed: bool, owner: str) -> str:
    request_id = row["request_id"]
    try:
        if decision == "reject":
            updated = _decide_pending(request_id, user, db.STATUS_REJECTED)
        else:
            updated = db.get(request_id)
            if updated is not None and updated["status"] == db.STATUS_DELETING:
                updated = _finish(updated, user, resumed=resumed, emit=False)
        return _BULK_OUTCOME.get((updated or {}).get("status"), "failed")
    except DeleteRequestError as exc:
        return "skipped" if exc.code in _BULK_SKIPPED else "failed"
    except Exception:  # noqa: BLE001 -- one request failing never stops the rest
        logger.error("evidence delete request bulk decision failed: %s", request_id, exc_info=True)
        return "failed"
    finally:
        if decision == "delete":
            _release(request_id, owner)


def _end(decision: str, owner: str, runs: list[dict], left: list[tuple[dict, bool, dict]],
         stop: threading.Event) -> None:
    """End a bulk call: requests it did not carry out count ``failed`` and lose their claims (a delete stays
    ``deleting`` for ``recover_deleting``), every run ends ``finished`` and each block's chat reads again."""
    stop.set()
    for row, _resumed, run in left:
        if decision == "delete":
            _release(row["request_id"], owner)
        _count(run, "failed")
    now = now_iso()
    for run in runs:
        try:
            db.finish_bulk(run["bulk_id"], now)
        except Exception:  # noqa: BLE001 -- the run reads ``stopped`` once its heartbeat is stale
            logger.warning("evidence delete bulk end failed: %s", run["bulk_id"], exc_info=True)
        _signal(run["rows"][-1])


def _carry_out(user: dict, decision: str, owner: str, runs: list[dict], queue: list[tuple[dict, bool, dict]],
               stop: threading.Event) -> None:
    """The bulk thread: one request after another; each moves its run's counts, then its chat reads again."""
    carried = 0
    try:
        for row, resumed, run in queue:
            outcome = _carry_out_one(row, user, decision, resumed, owner)
            carried += 1
            _count(run, outcome)
            _signal(row)
    finally:
        _end(decision, owner, runs, queue[carried:], stop)


def decide_many(user: dict, body: Any) -> dict:
    """Take in a bulk delete / reject and answer at once; a thread carries the requests out one by one. Never
    all-or-nothing: each ends ``done`` (deleted or rejected), ``skipped`` (already decided or expired, carried out
    elsewhere, or the file was in the report or already gone) or ``failed`` (also a delete whose report was not
    rebuilt: it stays ``deleting``). Each chat block of the call gets its own run (``chat_groups``' ``bulk``); 409
    ``evidence_delete_request_bulk_running`` while one of them has a run going on. A delete is recorded here
    (``deleting``), so the rest of a run a stopped process left is finished by ``recover_deleting``. Requests that
    are not found or not decidable by ``user`` are left out (``refused``)."""
    decision, ids = _bulk_items(body)
    rows: list[dict] = []
    refused: list[str] = []
    first_error: Optional[DeleteRequestError] = None
    for request_id in ids:
        try:
            row = get_row(request_id)
            require_permission(user, UPDATE, row["project_id"])
            rows.append(row)
        except DeleteRequestError as exc:
            refused.append(request_id)
            first_error = first_error or exc
    if not rows:
        raise first_error
    blocks: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        blocks.setdefault((row.get("source_doc_id") or "", _block_id(row)), []).append(row)
    owner = uuid.uuid4().hex
    runs: list[dict] = []
    try:
        started, stale = now_iso(), _ago(BULK_STALE)
        for (doc_id, block_id), block_rows in blocks.items():
            run = {"bulk_id": uuid.uuid4().hex[:24], "rows": block_rows}
            if not db.start_bulk(stale, bulk_id=run["bulk_id"], source_doc_id=doc_id, block_id=block_id,
                                 project_id=block_rows[0]["project_id"], group_id=block_rows[0]["group_id"],
                                 decision=decision, total=len(block_rows), started_at=started):
                raise DeleteRequestError(409, "evidence_delete_request_bulk_running",
                                         "a bulk decision of this block is going on")
            runs.append(run)
    except BaseException:
        for run in runs:
            db.drop_bulk(run["bulk_id"])
        raise
    queue: list[tuple[dict, bool, dict]] = []
    stop = threading.Event()
    try:
        now = now_iso()
        for run in runs:
            for row in run["rows"]:
                try:
                    resumed = False if decision == "reject" else _take_in(row, user, now, owner)
                except Exception:  # noqa: BLE001 -- the rest are still taken in
                    logger.error("evidence delete request bulk take-in failed: %s", row["request_id"], exc_info=True)
                    _count(run, "failed")
                    continue
                if resumed is None:
                    _count(run, "skipped")
                else:
                    queue.append((row, resumed, run))
            _signal(run["rows"][-1])
        threading.Thread(target=_beat, args=(owner, runs, stop), daemon=True,
                         name=f"evidence-delete-beat-{runs[0]['bulk_id']}").start()
        threading.Thread(target=_carry_out, args=(user, decision, owner, runs, queue, stop), daemon=True,
                         name=f"{BULK_THREAD}{runs[0]['bulk_id']}").start()
    except BaseException:
        _end(decision, owner, runs, queue, stop)
        raise
    stale = _ago(BULK_STALE)
    bulks = [_public_bulk(db.get_bulk(run["bulk_id"]), stale) for run in runs]
    return {"ok": True, "decision": decision, "bulk": bulks[0], "bulks": bulks, "refused": refused}


# ── retention and recovery ───────────────────────────────────────────────────

def expire_due(now: Optional[str] = None) -> int:
    """Pending requests past their retention end ``expired``; the files stay."""
    now = now or now_iso()
    expired = 0
    for row in db.list_expired_pending(now):
        if _expire(row, now) is not None:
            expired += 1
    return expired


def _decider(row: dict) -> Optional[dict]:
    from flowgate.account.identity.repository import users

    person = users.get_by_id(row["decided_by"]) if row.get("decided_by") else None
    return {"user_id": person["user_id"], "is_admin": bool(person.get("is_admin"))} if person else None


RECOVER_PAGE = 200


def recover_deleting(updated_before: Optional[str] = None) -> int:
    """Finish approved deletes left ``deleting`` since ``updated_before`` (default: ``RESUME_GRACE`` ago, so a delete
    just recorded elsewhere is left alone): a process stopped between the approval and the end, or the report was
    not rebuilt. Each is finished as the person who approved it (``_finish``); a request whose approver no longer
    exists ends ``failed``. One call reads every such request page by page, so neither a large bulk call nor requests
    that keep failing hold the rest back. A request a decision or a bulk call of any process holds (``_claim``) is
    left alone. Returns how many reached an end."""
    cutoff = updated_before or _ago(RESUME_GRACE)
    owner = uuid.uuid4().hex
    finished = 0
    seen: set[str] = set()  # a rebuild that fails again moves its row to a later page of this same call
    after: Optional[tuple[str, str]] = None
    while True:
        page = db.list_deleting(cutoff, limit=RECOVER_PAGE, after=after)
        for listed in page:
            request_id = listed["request_id"]
            if request_id in seen:
                continue
            seen.add(request_id)
            try:
                if not _claim(request_id, owner):
                    continue
            except Exception:  # noqa: BLE001 -- the next sweep tries again
                logger.warning("evidence delete request recovery claim failed for %s", request_id, exc_info=True)
                continue
            try:
                row = db.get(request_id)
                if row is None or row["status"] != db.STATUS_DELETING:
                    continue
                person = _decider(row)
                if person is None:
                    updated = db.transition(request_id, (db.STATUS_DELETING,), db.STATUS_FAILED,
                                            result_code="evidence_delete_request_decider_missing")
                    _emit(updated)
                else:
                    updated = _finish(row, person, resumed=True)
                if updated is not None and updated["status"] != db.STATUS_DELETING:
                    finished += 1
            except Exception:  # noqa: BLE001 -- the next sweep tries again
                logger.warning("evidence delete request recovery failed for %s", request_id, exc_info=True)
            finally:
                _release(request_id, owner)
        if len(page) < RECOVER_PAGE:
            return finished
        after = (page[-1]["updated_at"], page[-1]["request_id"])


def sweep() -> dict:
    """The background sweep's part (``attachments.requests.service.sweep_all``, also right after startup)."""
    return {"expired": expire_due(), "recovered": recover_deleting()}
