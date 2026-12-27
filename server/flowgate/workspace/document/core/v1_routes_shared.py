"""Helpers shared by the outbound single-document routes.

``v1_routes`` and ``v1_routes_reads`` both answer through these: the failure envelope, the
document id checks, the read scope checks, review / test-run embeds and the live body resolution.
``v1_routes`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import re as _re
from typing import Any, Optional

from fastapi.responses import JSONResponse

from flowgate.workspace.conversation.repository import conversation_turns as conversation_turn_store
from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.infra.storage.paths import resolve_storage_path
# verify_bearer is not used here; the two route modules import it from this module.
from flowgate.ai.source.auth_outbound import verify_bearer, can_read_project, chat_edge_refusal, is_chat_token
from flowgate.shared import ai_run_ports
from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
from flowgate.workspace.conversation.turns.turn import ConversationTurnError
from flowgate.interaction.help.url import help_url
from flowgate.shared.id_validators import (
    validate_project_id,
    validate_group_id,
    validate_doc_id,
)
from flowgate.workspace.document.core.type_code import DOC_ID_TAIL_RE
import LogAssist.log as logger


def _parse_rejection_history(raw: Any) -> list:
    """DB rejection_history JSON string -> API list, with AI provider evidence attached.

    Every item gains ``rejection_provider``/``response_provider``
    (both nullable) via pipeline_service.enrich_rejection_history_provenance, the same
    one function the console-facing documents.py router calls, so the two read
    surfaces cannot report different providers for the same rejection.
    """
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    from flowgate.flow.workflow.pipeline.service import enrich_rejection_history_provenance
    # (T-1): each item also tells its actors (the AI, the issuer as requested_by only).
    return [db_reviews.rejection_actors(item) for item in enrich_rejection_history_provenance(parsed)]


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"ok": False, "http_status": status,
                 "error_message": message, "help_url": help_url()},
    )


def _shape_review(row: dict) -> dict:
    raw_findings = row.get("findings")
    findings: list = []
    if isinstance(raw_findings, str):
        try:
            parsed = json.loads(raw_findings)
            if isinstance(parsed, list):
                findings = parsed
        except (json.JSONDecodeError, TypeError):
            findings = []
    elif isinstance(raw_findings, list):
        findings = raw_findings
    return {
        "id": row.get("id"),
        "revision_no": row.get("revision_no"),
        "reviewer_id": row.get("reviewer_id"),
        # one shared builder for both read surfaces, so the key set and
        # the true/false/null normalization of fallback_used cannot drift apart.
        "review_provider": db_reviews.review_provider_payload(row),
        "actor": db_reviews.review_actor(row),          # (T-1)
        "review_intent": row.get("review_intent"),
        "superseded_review_id": row.get("superseded_review_id"),
        "verdict": row.get("verdict"),
        "finding_count": len(findings),
        "findings": findings,
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
        "created_at": row.get("created_at"),
    }


def _load_reviews(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        rows = db_reviews.list_by_doc(doc_id)
    except Exception:
        return None, []
    history = [_shape_review(row) for row in rows]
    return (history[0] if history else None), history


def _load_test_runs(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        from flowgate.delivery.verify.runs import service as test_run_service

        return test_run_service.load_test_run_embed(doc_id)
    except Exception:
        return None, []


def _file_content(doc: dict) -> Optional[str]:
    """Read the durable artifact used by non-live and legacy conversations."""
    from flowgate.infra.storage.body import file_body_read_state

    return file_body_read_state(doc)[1]


def _content_state(doc: dict, content) -> str:
    if "_snapshot_content_state" in doc:
        return doc["_snapshot_content_state"]
    from flowgate.infra.storage.body import body_path_state

    return "readable" if content is not None else body_path_state(doc)[1]


def _download_available(doc: dict) -> bool:
    """Return whether the row has a currently readable durable Markdown artifact."""
    file_path = doc.get("file_path")
    if not file_path:
        return False
    try:
        resolved = resolve_storage_path(file_path, doc.get("project_id"), branch=doc.get("branch", "main") or "main")
        return resolved is not None and resolved.is_file()
    except (OSError, ValueError, AttributeError):
        return False


def _document_filename(doc_id: str) -> str:
    if DOC_ID_TAIL_RE.search(doc_id) is None:
        raise ValueError(f"doc_id format is invalid: {doc_id!r}")
    return f"{doc_id}.md"


def _uses_live_conversation_content(doc: dict) -> bool:
    """Whether a CH's database turns, rather than its snapshot, are canonical now."""
    if doc.get("type_code") != "CH":
        return False
    try:
        return conversation_turn_store.migration_state(doc["doc_id"]) == "migrated"
    except Exception as exc:  # database trouble must not make ordinary document GET fail
        logger.warning(f"[document/{doc.get('doc_id')}] failed to resolve CH state: {exc}")
        return False


def _resolve_live_content(doc: dict) -> Optional[str]:
    """Resolve the body visible now, falling back to the durable file artifact."""
    if _uses_live_conversation_content(doc):
        try:
            return ai_run_ports.chat_edge_ai_body(
                conversation_markdown_service.render_markdown(doc["doc_id"])["content"])
        except ConversationTurnError as exc:
            logger.warning(
                f"[document/{doc.get('doc_id')}] live CH render failed; using file snapshot: {exc}"
            )
            try:
                return _file_content(doc)
            except OSError as file_exc:
                logger.warning(
                    f"[document/{doc.get('doc_id')}] failed to read CH file fallback: {file_exc}"
                )
                return None
    return _file_content(doc)


_LEGACY_PROJECT_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+$")
_LEGACY_GROUP_SEQ_RE = _re.compile(r"^\d{4}$")
_LEGACY_DOC_CODE_RE = _re.compile(r"^[A-Z]+\d{4}$")
_LEGACY_GROUP_ID_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+-__ALL__-\d{4}$")
_LEGACY_DOC_ID_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+-__ALL__-\d{4}-[A-Z]+\d{4}$")


def _validate_outbound_project_id(project: str) -> None:
    try:
        validate_project_id(project)
    except ValueError:
        if not _LEGACY_PROJECT_RE.fullmatch(project):
            raise ValueError(f"project_id format is invalid: {project!r}")


def _validate_outbound_doc_id(doc_id: str) -> None:
    if _LEGACY_DOC_ID_RE.fullmatch(doc_id):
        return
    validate_doc_id(doc_id)


def _compose_group_doc_ids(project: str, module: str, group: str, doc: str) -> tuple[str, str]:
    _validate_outbound_project_id(project)

    if _LEGACY_GROUP_ID_RE.fullmatch(group):
        group_id = group
    else:
        if not _LEGACY_GROUP_SEQ_RE.fullmatch(group):
            raise ValueError(f"group_id format is invalid: {group!r}")
        group_id = f"{project}-{module}-{group}"

    if _LEGACY_DOC_ID_RE.fullmatch(doc):
        doc_id = doc
        if not doc_id.startswith(f"{group_id}-"):
            raise ValueError(f"doc_id format is invalid: {doc!r}")
    else:
        if not _LEGACY_DOC_CODE_RE.fullmatch(doc):
            raise ValueError(f"doc_id format is invalid: {doc!r}")
        doc_id = f"{group_id}-{doc}"

    return group_id, doc_id


_ATTACHMENT_KIND_FORBIDDEN = frozenset({"none"})


def _validate_document_scope(auth: dict, document: dict, doc_id: str) -> Optional[JSONResponse]:
    if not can_read_project(auth, document.get("project_id")):
        return _fail(403, "You do not have permission to read this project")
    if auth.get("_is_user_jwt") or auth.get("doc_ref") == doc_id:
        return None
    group_id = auth.get("group_id")
    if group_id and group_id == document.get("group_id"):
        return None
    return _fail(403, "This token is not scoped to this document.")


def _validate_document_read_scope(auth: dict, document: dict, doc_id: str) -> Optional[JSONResponse]:
    """Read-only routes: a chat token reads any document its caller may read."""
    if is_chat_token(auth):
        if not can_read_project(auth, document.get("project_id")):
            return _fail(403, "You do not have permission to read this project")
        return None
    return _validate_document_scope(auth, document, doc_id)


def _attachment_read_kind(auth: dict):
    """Single-source reuse: the same kind judgment the source tools use.

    A token whose effective source-access kind is ``none`` gets no attachment API either
    (list/read/copy alike) -- attachments are additional access ON TOP OF source access,
    never a side door around it.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    kind, _reason = tool_registry.kind_for_token(auth)
    if kind in _ATTACHMENT_KIND_FORBIDDEN:
        return kind, _fail(403, "This token has no source access; attachment access is unavailable.")
    return kind, None


def _attachment_briefs(doc_id: str) -> list:
    """Attachment metadata for document GET discovery -- never the
    content. Raises ``AttachmentError`` on a registry/storage failure instead of
    swallowing it into ``[]``: an empty list means a confirmed
    absence of attachments, so a service failure must surface as an error the caller can
    tell apart from that, not silently collapse into the same envelope."""
    from flowgate.workspace.document import attachments

    try:
        data = attachments.list_attachments(doc_id)
    except attachments.AttachmentError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise attachments.unexpected(
            exc, operation="worker:document_get:attachments", doc_id=doc_id
        ) from exc
    return [
        {
            "filename": row.get("filename"),
            "size": row.get("size"),
            "content_type": row.get("content_type"),
            "uploaded_at": row.get("uploaded_at"),
        }
        for row in data.get("attachments") or []
    ]


def _fail_with(status: int, message: str, extra: Optional[dict] = None) -> JSONResponse:
    """Attach the extra required fields on a failure response (candidates, revision, ...)."""
    content: dict = {
        "ok": False,
        "http_status": status,
        "error_message": message,
        "help_url": help_url(),
    }
    if extra:
        content.update(extra)
    return JSONResponse(status_code=status, content=content)

