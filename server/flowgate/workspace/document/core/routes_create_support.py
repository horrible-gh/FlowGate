"""Helpers for creating related, next-empty and auto-draft documents in the documents router.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from flowgate.workspace.document.core.routes_common import document_write_ports
import re as _re
from typing import Any, Optional
from fastapi.responses import JSONResponse
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.infra.storage import paths as storage_paths

from flowgate.workspace.document.core.routes_common import _get_project_branch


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


def _tr2_error_response(exc) -> JSONResponse:
    from flowgate.delivery.report.tr2.errors import TR2_ERRORS as _TR2_ERRORS, error_payload
    return JSONResponse(status_code=_TR2_ERRORS[exc.code].http_status,
                        content=error_payload(exc.code, details=exc.details))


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
