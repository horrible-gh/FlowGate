"""Intake of AI attachment upload requests: who is asking, the card a request is aimed at, and staging a file.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db

from flowgate.workspace.document.attachments.naming import (
    original_display_name,
    resolve_content_type,
    sanitize_attachment_name,
)
from flowgate.workspace.document.attachments.requests.staging import (
    BLOB_NAME, CARD_SCOPES, NOTE_MAX_CHARS, REQUEST_KINDS, RESERVED_PREFIX, RequestError, _O_BINARY, _emit, _later,
    staging_dir,
)


# ── who is asking (token -> requester) ──────────────────────────────────────

@dataclass
class Requester:
    origin: str
    project_id: str
    flow_id: str
    token_id: str
    ai_run_id: Optional[str]
    issued_to: Optional[str]
    provider_name: Optional[str]
    source_doc_id: Optional[str]
    graph_run_id: Optional[str] = None
    node_key: Optional[str] = None
    run_start_seq: Optional[int] = None
    run: dict = field(default_factory=dict)
    token: dict = field(default_factory=dict)


def _provider_name(run: dict) -> Optional[str]:
    provider = run.get("provider")
    if isinstance(provider, dict):
        provider = provider.get("name") or provider.get("id")
    value = provider or run.get("provider_name") or run.get("provider_id")
    return str(value)[:200] if value else None


def _graph_error(exc: Exception) -> RequestError:
    status = int(getattr(exc, "status", 403) or 403)
    code = str(getattr(exc, "code", "") or "forbidden")
    if code in ("run_finished", "chat_run_finished"):
        return RequestError(409, "attachment_request_run_finished",
                            "this AI run has already finished; requests come from a live run")
    if code in ("run_cancelled", "chat_run_cancelled", "chat_document_run_cancelled"):
        return RequestError(409, "attachment_request_run_cancelled", "this AI run is being cancelled")
    if status == 401 or code == "unauthorized":
        return RequestError(401, "attachment_request_unauthorized", "a live AI run token is required")
    return RequestError(403, "attachment_request_forbidden", "this token may not request attachment uploads")


def _require_kind(token: dict) -> None:
    from flowgate.ai.source.tools import registry as tool_registry

    kind, _reason = tool_registry.kind_for_token(token)
    if kind not in REQUEST_KINDS:
        raise RequestError(403, "attachment_request_forbidden",
                           "a token without source access cannot request attachment uploads")


def _chat_requester(run: dict, token: dict) -> Requester:
    return Requester(
        origin="chat", project_id=str(run.get("project_id") or token.get("project") or ""),
        flow_id=str(token.get("group_id") or run.get("group_id") or ""), token_id=str(token.get("token_id") or ""),
        ai_run_id=run.get("run_id"), issued_to=token.get("issued_to") or run.get("issued_to"),
        provider_name=_provider_name(run), source_doc_id=run.get("doc_ref") or token.get("doc_ref"),
        run_start_seq=run.get("chat_start_seq"), run=run, token=token,
    )


def _card_requester(run: dict, token: dict) -> Requester:
    from flowgate.flow.graph.read import authz as graph_authz

    graph_authz._live(run)
    mapped = graph_authz._worker_binding(token, run)
    return Requester(
        origin="card", project_id=str(token.get("project") or token.get("project_id") or run.get("project_id") or ""),
        flow_id=str(mapped.get("group_id") or token.get("group_id") or ""), token_id=str(token.get("token_id") or ""),
        ai_run_id=run.get("run_id"), issued_to=token.get("issued_to") or run.get("issued_to"),
        provider_name=_provider_name(run), source_doc_id=token.get("doc_ref"),
        graph_run_id=mapped.get("run_id"), node_key=mapped.get("node_key"), run=run, token=token,
    )


def requester_from_raw_token(raw: Optional[str]) -> Requester:
    """HTTP transport (CLI providers, remote Agents): the Bearer of a live chat or card run."""
    from flowgate.flow.graph.engine.errors import GraphApiError

    if not raw:
        raise RequestError(401, "attachment_request_unauthorized", "a live AI run token is required")
    try:
        from flowgate.flow.card.document_edit.chat import authz as chat_authz
        from flowgate.flow.graph.read import authz as graph_authz

        token = graph_authz.verify(raw)
        scope = token.get("action_scope")
        if scope == "chat":
            run, token = chat_authz.authorize_chat_run(chat_authz.CLI, raw, None)
            _require_kind(token)
            return _chat_requester(run, token)
        if scope in CARD_SCOPES:
            run = chat_authz._get_run_record(token.get("ai_run_id"))
            if run is None:
                raise RequestError(409, "attachment_request_run_finished", "this AI run has already finished")
            _require_kind(token)
            return _card_requester(run, token)
    except GraphApiError as exc:
        raise _graph_error(exc) from exc
    raise RequestError(403, "attachment_request_forbidden", "only chat and card AI runs can request attachment uploads")


def requester_from_run(run: dict) -> Requester:
    """API transport: the worker hands over its own live run record (in-process tool)."""
    from flowgate.flow.graph.engine.errors import GraphApiError

    try:
        from flowgate.flow.card.document_edit.chat import authz as chat_authz
        from flowgate.account.identity.repository import tokens as db_tokens

        if run.get("action_scope") == "chat":
            run, token = chat_authz.authorize_chat_run(chat_authz.API, None, run)
            _require_kind(token)
            return _chat_requester(run, token)
        if run.get("action_scope") in CARD_SCOPES:
            token_id = run.get("current_token_id") or run.get("token_id")
            token = db_tokens.get_by_id(token_id) if token_id else None
            if token is None or chat_authz.token_live(token) != chat_authz.LIVE:
                raise RequestError(401, "attachment_request_unauthorized", "the run token is no longer live")
            _require_kind(token)
            return _card_requester(run, token)
    except GraphApiError as exc:
        raise _graph_error(exc) from exc
    raise RequestError(403, "attachment_request_forbidden", "only chat and card AI runs can request attachment uploads")


# ── the card a request is aimed at ──────────────────────────────────────────

@dataclass
class TargetView:
    flow_id: str
    node_key: str
    exists: bool
    doc_id: Optional[str]
    title: Optional[str]
    doc_type: Optional[str] = None


def _project_card(flow_id: str, node_key: str) -> TargetView:
    """The card exactly as the Designer's Canvas read draws it (same projection, default view),
    read-only: no identity save, no reconcile, no job dispatch. Joins an open guard transaction."""
    from flowgate.flow.graph.projection.flow_snapshot import protected_ids, read_snapshot
    from flowgate.flow.graph.canvas import canvas as canvas_service
    from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
    from flowgate.flow.graph.canvas.identity_keeper import (
        IdentityResult,
        keys_from_record,
        sequence_tag_of,
    )
    from flowgate.flow.graph.store import layout_store

    group = canvas_service.load_flow(flow_id)

    def read() -> TargetView:
        snap = read_snapshot(flow_id)
        project_id = group.get("project_id")
        allowed = {d["doc_id"] for d in snap.documents
                   if d.get("group_id") == flow_id and d.get("project_id") == project_id}
        protected = protected_ids(snap.rows)
        ident = IdentityResult(snap, keys_from_record(snap.rows, layout_store.identity_record(flow_id), protected),
                               protected, sequence_tag_of(snap))
        raw = canvas_service._read(group, None, ident, None, None,
                                   lookup=lambda ids: {k: v for k, v in snap.docs_by_id.items()
                                                       if k in ids and k in allowed})
        for node in raw.get("nodes") or []:
            if node.get("node_key") != node_key:
                continue
            document = node.get("document") or None
            doc_id = document.get("doc_id") if isinstance(document, dict) else None
            if doc_id not in allowed:
                doc_id = None
            return TargetView(flow_id, node_key, True, doc_id, node.get("title"),
                              (document or {}).get("type_code") if isinstance(document, dict) else node.get("doc_type"))
        return TargetView(flow_id, node_key, False, None, None)

    return with_read_snapshot(read)


def _assert_flow_open(flow_id: str) -> None:
    from flowgate.workspace.document.workflow import process as process_service
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(flow_id)
    if not group or group.get("deleted_at"):
        raise RequestError(404, "attachment_target_flow_not_found", "the target Flow does not exist")
    if db_groups.is_archived(flow_id):
        raise RequestError(409, "attachment_target_not_mutable", "the target Flow is archived", reason="flow_archived")
    if process_service.is_group_disposed(flow_id):
        raise RequestError(409, "attachment_target_not_mutable", "the target Flow is disposed", reason="group_disposed")


# ── intake ───────────────────────────────────────────────────────────────────

@dataclass
class Intake:
    filename: Optional[str]
    note: Optional[str]
    target: Any


def parse_meta(meta: Any) -> Intake:
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise RequestError(422, "attachment_request_invalid", "meta must be a JSON object")
    unknown = set(meta) - {"filename", "note", "target"}
    if unknown:
        raise RequestError(422, "attachment_request_invalid", f"unknown field: {sorted(unknown)[0]}")
    filename = meta.get("filename")
    if filename is not None and not isinstance(filename, str):
        raise RequestError(422, "attachment_request_invalid", "filename must be a string")
    note = meta.get("note")
    if note is not None:
        if not isinstance(note, str):
            raise RequestError(422, "attachment_request_invalid", "note must be a string")
        note = "".join(ch for ch in note if ch == "\n" or ord(ch) >= 32)[:NOTE_MAX_CHARS] or None
    return Intake(filename, note, meta.get("target"))


def _checked_name(raw: Optional[str], policy: dict) -> str:
    safe = sanitize_attachment_name(raw)
    if safe.startswith(RESERVED_PREFIX):
        raise RequestError(422, "attachment_request_filename_reserved",
                           "this filename prefix is reserved", filename=safe)
    if len(safe.encode("utf-8")) > int(policy["max_filename_bytes"]):
        raise RequestError(422, "attachment_request_filename_too_long",
                           f"the filename is longer than {policy['max_filename_bytes']} bytes", filename=safe,
                           limit=int(policy["max_filename_bytes"]))
    ext = Path(safe).suffix.lstrip(".").lower()
    if ext and ext in set(policy.get("blocked_extensions") or []):
        raise RequestError(422, "attachment_request_extension_blocked",
                           f"files with the .{ext} extension cannot be requested in this project", filename=safe)
    return safe


def _check_quotas(requester: Requester, view: TargetView, policy: dict, size_hint: Optional[int]) -> None:
    if requester.ai_run_id and db.count_for_run(requester.ai_run_id) >= int(policy["max_requests_per_run"]):
        raise RequestError(429, "attachment_request_run_limit",
                           f"this run already made {policy['max_requests_per_run']} attachment requests",
                           limit=int(policy["max_requests_per_run"]))
    if db.count_open_for_node(view.flow_id, view.node_key) >= int(policy["max_pending_per_target"]):
        raise RequestError(429, "attachment_request_pending_limit",
                           f"this card already has {policy['max_pending_per_target']} requests waiting for a decision",
                           limit=int(policy["max_pending_per_target"]))
    if size_hint is not None:
        total = db.pending_bytes_for_project(requester.project_id) + int(size_hint)
        if total > int(policy["max_pending_bytes_per_project"]):
            raise RequestError(507, "attachment_request_storage_limit",
                               "the project's waiting attachment requests use up their storage allowance",
                               limit_bytes=int(policy["max_pending_bytes_per_project"]))


class _Sink:
    """Streams one upload into the staging directory: O_EXCL create, size cap, sha256."""

    def __init__(self, path: Path, limit: int):
        self.path = path
        self.limit = int(limit)
        self.size = 0
        self.digest = hashlib.sha256()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY)

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.limit:
            raise RequestError(413, "attachment_request_too_large",
                               f"the file exceeds the {self.limit} byte limit", limit_bytes=self.limit)
        self.digest.update(chunk)
        os.write(self.fd, chunk)

    def finish(self) -> tuple[int, str]:
        os.fsync(self.fd)
        os.close(self.fd)
        self.fd = None
        return self.size, self.digest.hexdigest()

    def abort(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


def _store(requester: Requester, intake: Intake, raw_name: Optional[str], safe: str, view: TargetView,
           policy: dict, request_id: str, size: int, sha256: str) -> dict:
    from flowgate.infra.storage import paths as storage_paths

    # The real size is known now; the project allowance is checked again with it.
    total = db.pending_bytes_for_project(requester.project_id) + int(size)
    if total > int(policy["max_pending_bytes_per_project"]):
        raise RequestError(507, "attachment_request_storage_limit",
                           "the project's waiting attachment requests use up their storage allowance",
                           limit_bytes=int(policy["max_pending_bytes_per_project"]))
    blob = staging_dir(requester.project_id, request_id) / BLOB_NAME
    row = db.create(
        request_id=request_id, project_id=requester.project_id, group_id=view.flow_id, origin=requester.origin,
        source_doc_id=requester.source_doc_id, target_flow_id=view.flow_id, target_node_key=view.node_key,
        target_doc_id=view.doc_id, target_title=(view.title or None), ai_run_id=requester.ai_run_id,
        graph_run_id=requester.graph_run_id, token_id=requester.token_id, requested_by=requester.issued_to,
        provider_name=requester.provider_name, original_filename=original_display_name(intake.filename or raw_name),
        filename=safe, size=size, content_type=resolve_content_type(safe), content_sha256=sha256,
        staging_path=storage_paths.to_storage_relative(blob, requester.project_id), note=intake.note,
        run_start_seq=requester.run_start_seq if requester.origin == "chat" else None,
        expires_at=_later(int(policy["request_retention_days"])),
    )
    _emit(row)
    return row


def _source_root(requester: Requester) -> Path:
    """The worktree an API-provider run works in — the only place its files can come from."""
    from flowgate.flow.graph.ports import graph_source_hooks

    run, token = requester.run, requester.token
    root = None
    try:
        root = graph_source_hooks.source_root(token, project_id=requester.project_id, group_id=run.get("group_id"))
    except graph_source_hooks.GraphSourceError as exc:
        raise RequestError(409, "attachment_request_source_unavailable", exc.message) from exc
    if root is None:
        recorded = run.get("source_root")
        if recorded:
            root = Path(str(recorded))
        else:
            from flowgate.delivery.gate.merge import review as git_service

            found, _reason = git_service.effective_src_root_ex(requester.project_id, run.get("group_id"))
            root = found
    if not root or not Path(root).is_dir():
        raise RequestError(409, "attachment_request_source_unavailable", "this run has no source tree to read the file from")
    return Path(root).resolve()
