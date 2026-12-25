"""Shared pieces of the inbound endpoint: the router, the submission limits and the dry-run reply, the
permission mapping, path validation, the request models, the failure envelope, bearer and id normalization
and the storage path of a submission.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import os
import pathlib
import re
from typing import Optional

import sqlalchemy as sa
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, model_validator

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.account.settings.system import runtime_values as _runtime_values
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.core.constants import WORK_PLAN_TYPE
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workplan.plan import service as work_plan_service
from flowgate.infra.storage.paths import document_path
from flowgate.interaction.help.url import help_url as _help_url
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
)


router = APIRouter(prefix="/api/v1", tags=["Inbox"])

# ── Environment variables ──────────────────────────────────────────────────────────────────

_CONTENT_MAX_DEFAULT = 10 * 1024 * 1024  # 10 MB

_DRYRUN_MAX_DEFAULT = 5  # max dry-run attempts per token (dry-run)


def _content_max() -> int:
    """Largest document an AI may submit, in bytes (System > AI run; the environment until saved)."""
    saved = _runtime_values.stored_int("inbox_content_max_bytes")
    if saved is not None:
        return saved
    try:
        return int(os.environ.get("FLOWGATE_INBOX_CONTENT_MAX") or _CONTENT_MAX_DEFAULT)
    except (ValueError, TypeError):
        return _CONTENT_MAX_DEFAULT


def _dryrun_max() -> int:
    """Per-token dry-run attempt limit, default 5. The one place it is read:
    conversation turns ask this function too (System > AI run; the environment until saved).
    """
    saved = _runtime_values.stored_int("inbox_dryrun_max")
    if saved is not None:
        return saved
    try:
        return int(os.environ.get("FLOWGATE_INBOX_DRYRUN_MAX", _DRYRUN_MAX_DEFAULT))
    except (ValueError, TypeError):
        return _DRYRUN_MAX_DEFAULT


def _truthy(v) -> bool:
    """Normalize a dry_run flag defensively.

    `bool(body.get("dry_run"))` would treat the string "false" as truthy. JSON booleans
    are the normal path, but a client may send a string/int, so accept those explicitly.
    None / missing / anything else → False (backward-compatible: existing callers unaffected).
    """
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes", "on")
    return False


_DRY_RUN_COPY = {
    "ko": {
        "limit": "Dry-run 한도({limit}회) 도달. 실제 제출하거나 새 토큰을 요청하세요.",
        "ok": "Dry-run OK. 이대로 제출하면 등록됩니다. 아무것도 등록되지 않았습니다.",
    },
    "en": {
        "limit": "The dry-run limit ({limit}) has been reached. Submit for real or request a new token.",
        "ok": "Dry-run OK. Submitting this payload will register it; this check registered nothing.",
    },
    "ja": {
        "limit": "Dry-runの上限({limit}回)に達しました。実際に提出するか、新しいトークンを要求してください。",
        "ok": "Dry-run OK。このペイロードを提出すると登録されます。この確認では何も登録されていません。",
    },
}


# What the first end of a test card's review is answered with, once per round (``case_review_confirm``).
_CASE_REVIEW_CONFIRM_COPY = {
    "ko": {
        "ask": "진짜 더 없지? 빠진 케이스가 있으면 지금 모두 등록해라. 없으면 다시 끝을 알려라.",
        "last": " 케이스 등록은 이번이 마지막이다.",
    },
    "en": {
        "ask": ("Is there really no case missing? If one is, register all of them now. If none is, tell the end "
                "of the review again."),
        "last": " This is the last time cases can be registered.",
    },
    "ja": {
        "ask": ("本当にもうないか。抜けているケースがあれば今すべて登録する。なければもう一度終わりを知らせる。"),
        "last": " ケースの登録は今回が最後である。",
    },
}


def _maybe_dry_run(
    body: dict, token_rec: dict, would_register: dict, locale: str
) -> Optional[JSONResponse]:
    """Shared dry-run short-circuit for all three inbox handlers.

    Returns:
      - None when this is not a dry-run → caller proceeds to the real side-effect path,
        byte-for-byte unchanged (backward compatibility).
      - HTTP 200 dry-run response (validation passed; every side effect skipped except the
        per-token counter +1) when under the limit.
      - HTTP 429 when the per-token dry-run limit is already reached (no counter bump).

    MUST be invoked only after all validation has fully passed and immediately before
    the first side effect, so a dry-run can never reach numbering/storage/DB/consume/SSE.
    This ordering is the structural guarantee behind the side-effect-zero invariant.
    Validation *failures* never reach here (handlers already returned _fail), so a failed
    dry-run carries the exact same status/message as a real submission and is not counted.
    """
    if not _truthy(body.get("dry_run")):
        return None

    limit = _dryrun_max()
    copy = _DRY_RUN_COPY.get(locale) or _DRY_RUN_COPY["ko"]
    cnt = int(token_rec.get("dry_run_count") or 0)
    if cnt >= limit:
        # limit-exceeded body carries the counters alongside the _fail shape.
        return JSONResponse(status_code=429, content={
            "ok": False,
            "http_status": 429,
            "error_message": copy["limit"].format(limit=limit),
            "help_url": _help_url(),
            "dry_run_count": cnt,
            "dry_run_remaining": 0,
        })

    # The only side effect a dry-run is allowed to have.
    token_service.increment_dry_run(token_rec["token_id"])
    return JSONResponse(status_code=200, content={
        "ok": True,
        "dry_run": True,
        "would_register": would_register,
        "dry_run_count": cnt + 1,
        "dry_run_remaining": limit - (cnt + 1),
        "message": copy["ok"],
    })


# ── Permission mapping ───────────────────────────────────────────────────────

# new action: doc_type → required permission
_NEW_PERM_MAP: dict[str, str] = {
    "AC": "project.document.approve",
    "RJ": "project.document.reject",
}
_NEW_PERM_DEFAULT = "project.document.create"


def _permission_for_new(doc_type: str) -> str:
    return _NEW_PERM_MAP.get(doc_type.upper(), _NEW_PERM_DEFAULT)


# ── Path validation ─────────────────────────────────────────────────────

def validate_doc_path(doc_path: str, scratch_dir: str) -> bool:
    """Verify that doc_path is within the scratch_dir prefix."""
    p = pathlib.Path(doc_path)
    if not p.is_absolute():
        return False
    if str(p).startswith("\\\\"):  # UNC
        return False
    real = os.path.realpath(doc_path)
    if real != os.path.abspath(doc_path):
        return False  # symlink
    return real.lower().startswith(os.path.realpath(scratch_dir).lower())


# ── Pydantic schema ───────────────────────────────────────────────────────────
# NF-01: InboxNewRequest/InboxEditRequest are not used directly by the current route handler.
# Because the handler uses manual JSON parsing, validation errors return 400 instead of
# 422 (Pydantic) to preserve TSR021 SC-06-A/B expectations. Cleanup (B) adopted to prevent response-code regression.

class InboxNewRequest(BaseModel):
    project: str
    module: str
    group_name: str
    action: str  # "new"
    prev_doc_id: str
    doc_type: str
    title: Optional[str] = None
    doc_path: Optional[str] = None
    content: Optional[str] = None

    @model_validator(mode="after")
    def check_xor(self) -> "InboxNewRequest":
        has_path = self.doc_path is not None
        has_content = self.content is not None
        if has_path == has_content:
            raise ValueError("Exactly one of doc_path or content must be provided")
        return self


class InboxEditRequest(BaseModel):
    project: str
    module: str
    group_name: str
    action: str  # "edit"
    doc_id: str
    edit_reason: str
    linked_doc_id: Optional[str] = None
    doc_path: Optional[str] = None
    content: Optional[str] = None

    @model_validator(mode="after")
    def check_xor(self) -> "InboxEditRequest":
        has_path = self.doc_path is not None
        has_content = self.content is not None
        if has_path == has_content:
            raise ValueError("Exactly one of doc_path or content must be provided")
        return self

    @model_validator(mode="after")
    def check_edit_reason(self) -> "InboxEditRequest":
        valid = {"rejected", "qna_followup", "user_comment", "worker_self"}
        if self.edit_reason not in valid:
            raise ValueError("edit_reason value is invalid")
        return self


def _fail(
    status: int,
    message: str,
    help_url: str | None = None,
    error: dict | None = None,
) -> JSONResponse:
    """The one failure envelope. `error_message` is unchanged and still the field every
    existing caller reads; `error` is the normalized object (code + details.reason), present only when supplied."""
    help_url = help_url or _help_url()
    content: dict = {
        "ok": False,
        "http_status": status,
        "error_message": message,
        "help_url": help_url,
    }
    if error is not None:
        content["error"] = error
    return JSONResponse(status_code=status, content=content)


# ── Bearer token extraction ──────────────────────────────────────────────────────────

def _extract_bearer(request: Request) -> Optional[str]:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[len("Bearer "):]
    return None


# ── Group resolution ────────────────────────────────────────────────────────────────

_LEGACY_GROUP_SEQ_RE = re.compile(r"^\d{4}$")
_LEGACY_DOC_CODE_RE = re.compile(r"^[A-Z]+\d{4}$")
_LEGACY_GROUP_ID_RE = re.compile(r"^[a-z0-9_\-]+-__ALL__-\d{4}$")
_LEGACY_DOC_ID_RE = re.compile(r"^[a-z0-9_\-]+-__ALL__-\d{4}-[A-Z]+\d{4}$")


def _normalize_group_name(project_id: str, module: str, group_name: str) -> str:
    if _LEGACY_GROUP_ID_RE.fullmatch(group_name):
        return group_name
    try:
        validate_group_id(group_name)
        return group_name
    except ValueError:
        if _LEGACY_GROUP_SEQ_RE.fullmatch(group_name):
            return f"{project_id}-{module}-{group_name}"
        raise ValueError(f"Invalid group_id format: {group_name!r}")


def _normalize_doc_id(group_id: str, doc_id: str) -> str:
    if _LEGACY_DOC_ID_RE.fullmatch(doc_id):
        return doc_id
    try:
        validate_doc_id(doc_id)
        return doc_id
    except ValueError:
        if _LEGACY_DOC_CODE_RE.fullmatch(doc_id):
            return f"{group_id}-{doc_id}"
        raise ValueError(f"Invalid doc_id format: {doc_id!r}")


def _build_doc_id(group_id: str, doc_code: str) -> str:
    return f"{group_id}.{doc_code}" if "." in group_id else f"{group_id}-{doc_code}"


def _resolve_group(project_id: str, group_name: str) -> Optional[dict]:
    """Return groups record for group_name. group_name is a canonical group_id.

    Use direct lookup only after validate_group_id passes; never match by title.
    """
    grp = db_groups.get_by_id(group_name)
    if grp and grp.get("project_id") == project_id:
        return grp
    return None


# ── document_types validation ────────────────────────────────────────────────────────

def _is_valid_doc_type(doc_type: str, project_id: str) -> bool:
    store = get_store()
    _t = tables.document_types.c
    row = store._fetch_one(
        sa.select(_t.id).where(
            _t.type_code == doc_type, sa.or_(_t.project_id.is_(None), _t.project_id == project_id),
            _t.is_active == 1)
    )
    return row is not None


# ── resolve_storage_path ──────────────────────────────────────────────────────

def _resolve_storage_path(
    project_id: str,
    module: str,
    group: dict,
    doc_id: str,
    branch: str = "main",
    doc_type: Optional[str] = None,
) -> pathlib.Path:
    """Return canonical storage path from document identity.

    The filename is composed of a short doc_code (`{seq}-{type}`) prefix plus `document.md`
    (consistent with other callers, e.g. `0002-M_document.md`).
    If a canonical full ID is given, the group prefix is stripped to use only the short code.

    A work plan (WP) is the one type whose canonical body is not prose: it is stored as
    `..._document.json`. Giving a JSON body a `.md` name would make
    the viewer, search and backup all treat it as text.
    """
    group_code = group["group_id"]
    if doc_id.startswith(group_code + "."):
        doc_code = doc_id[len(group_code) + 1:]
    elif doc_id.startswith(group_code + "-"):
        doc_code = doc_id[len(group_code) + 1:]
    else:
        doc_code = doc_id
    filename = "document.md"
    if (doc_type or "").upper() == WORK_PLAN_TYPE:
        filename = work_plan_service.DOCUMENT_FILENAME
    elif (doc_type or "").upper() == "TR2":
        filename = tr2_service.DOCUMENT_FILENAME
    return document_path(
        project_id=project_id,
        group_code=group_code,
        doc_code=doc_code,
        filename=filename,
        module=module,
        branch=branch,
    )


def _token_scratch_dir(project: str, token_id: str) -> str:
    """Return scratch directory path string (delegated to single source of truth, D10 fix).

    Delegates to token_service.scratch_dir_path() to consistently return a project_name-based path.
    Used as a fallback for legacy token records that lack a tokens.scratch_dir column.
    """
    return token_service.scratch_dir_path(project, token_id)
