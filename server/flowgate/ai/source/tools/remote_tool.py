"""Project-control remote tool — processing pipeline.

Orchestrates the 7-step pipeline for the remote tool API defined by
(message format) and  (storage):

  ① Authentication → 401 unauthorized        (not logged: subject unidentified)
  ② Permission     → 403 forbidden            (logged as denied)
  ③ Path validation → 422 invalid_request     (logged as error)
  ④ Request validity → 422 invalid_request     (logged as error)
  ⑤ Execute operation → 404 / 409 / 413 / 503  (logged per result)
  ⑥ History logging (both success and failure, after authentication passes)
  ⑦ Completion ment (on mutating-op success) → 200 response

adds `patch` (exact old_string/new_string edit), `stat`
(metadata only) and a byte window (`offset`/`length`) on `read`.

The router is thin and delegates everything here. This module owns the the plan
common envelope, the fail-fast error ordering, op-logging timing
, and the completion-ment condition.

Branch resolution note: the operation target is the project
*source root* `src_root(project_name, branch)`. the plan carries no branch in the
request and DB0007's grant has no branch column, so branch is taken from
`project_settings.branch` (default 'main') — the only spec-available source,
matching file_transfer_routes._get_src_root.
"""
from __future__ import annotations

from fastapi import HTTPException
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import codecs
import logging
import os
import re
import shutil
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.ai.source.repository import remote_tool_grants as db_grants
from flowgate.ai.source.repository import remote_tool_op_log as db_oplog
from flowgate.workspace.project.repository import projects as db_projects
# proposal 5-c: uses the same rule as the screens and the check so that only debris cleanup may delete recursively.
from flowgate.ai.source import path_exclusion_rules
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.graph.ports import graph_source_hooks
# the Designer card port of the step type judgement (stdlib only).
from flowgate.ai.invoke import worker_step_type_hooks
# v02gui 0015 T5: base_sha256 / masked-substitution / U+FFFD guards and post_write_check.
from flowgate.ai.source.tools import write_guard as remote_write_guard
from flowgate.infra.storage.paths import src_root
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.infra.storage.safe_path import (
    is_safe_relative,
    resolve_in_root,
    _under_root,
)

_logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

OPS = ("read", "diff", "log", "show", "merge_preview", "write", "grep", "glob", "remove", "patch", "stat", "move", "resolve_base_dirty")
_WORKER_GRANT_PREFIX = "worker_"
# The mutating step types live in tool_registry.MUTATING_STEP_TYPES — the single judgement
# point. This module reaches them through tool_registry.kind_for_token.
# Types whose own document type decides their source scope, ignoring any workflow
# sequence they happen to sit in (see _worker_token_step_type).
_SELF_SCOPED_WORK_TYPES = {"CH"}

# directory names never worth walking for a source
# scan. `server/.venv` alone dominated the measured 40s grep — it is dependency
# code, not project source, and every byte of it was being read and regex-matched.
# Skipped for grep and glob only; read/write/remove address files directly and are
# unaffected, so an explicit path into one of these directories still works.
_SCAN_EXCLUDE_DIRS = frozenset({".venv", "venv", "node_modules", ".git", "__pycache__"})

# operation → required scope. glob shares the grep scope.
# patch/stat deliberately reuse the existing write/read scopes — no new
# scope value, so remote_tool_grant_scope needs no migration and an investigation token that
# only holds read/grep is barred from patch automatically.
OP_SCOPE = {
    "read": "read",
    "diff": "read",
    "log": "read",
    "show": "read",
    "merge_preview": "read",
    "write": "write",
    "grep": "grep",
    "glob": "grep",
    "remove": "remove",
    "patch": "write",
    "move": "write",
    "stat": "read",
    "resolve_base_dirty": "write",
}

# the mutating-op set used to be the literal ("write", "remove") repeated at
# three decision points (mutation source-root gate / explorer SSE / continuation ment). patch
# has to appear at all three, and a single constant is what stops a future op from reaching
# two of them and silently landing in the base checkout (0205). `stat` is NOT here — it reads.
_MUTATING_OPS = frozenset({"write", "remove", "patch", "move", "resolve_base_dirty"})

# ③ path validation: ops whose only path-bearing field is `path`. grep/glob carry a second
# pattern field and keep their own branches. Leaving patch/stat out would skip ③ entirely.
_PATH_VALIDATE_SINGLE_FIELD_OPS = frozenset({"read", "diff", "log", "write", "remove", "patch", "stat"})

# HTTP status → the plan error code.
ERROR_CODE_BY_STATUS = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    422: "invalid_request",
    503: "unavailable",
}

# HTTP status → op_log result value (DB0007 §7.3·§7.5). 200 → success, 401 not logged.
RESULT_BY_STATUS = {
    403: "denied",
    422: "error",
    404: "not_found",
    409: "conflict",
    413: "too_large",
    503: "unavailable",
}

_MAX_WRITE_BYTES = 100 * 1024 * 1024   # 100 MB — write/patch result guard (413)
_MAX_READ_BYTES = 100 * 1024 * 1024    # 100 MB — read *window* guard
_GREP_FILE_SKIP_BYTES = 1024 * 1024    # 1 MB — skip large files when scanning
_STAT_SAMPLE_BYTES = 64 * 1024         # 64 KB — stat EOL/binary sample
_MAX_DIFF_BYTES = 1024 * 1024          # 1 MiB response cap for merge-base target patches
_MAX_LOG_COUNT = 1000                  # hard cap even when max_count is omitted
_MAX_CONFLICT_FILES = 200              # merge_preview conflict-file cap

_JST = timezone(timedelta(hours=9))


class _OpError(Exception):
    """Signals a fail-fast pipeline stop with an HTTP status (L0006 §7).

    ``details`` / ``message`` are optional (0205 P scenario 5): a write/remove
    rejected for a missing worktree carries a structured cause so the worker can
    cite exactly what is blocking it. Absent → the generic per-status envelope."""

    def __init__(
        self, status: int, *, details: Optional[dict] = None, message: Optional[str] = None
    ):
        super().__init__(f"remote tool op error: {status}")
        self.status = status
        self.details = details
        self.message = message


# ── ① Authentication ───────────────────────────────────────────────────────

def _authenticate(raw_token: Optional[str]) -> Optional[dict]:
    """Return the active grant for the token, or None (→ 401).

    Reuses token_service hashing/pepper/constant-time compare (the review — no
    duplicate crypto). A grant is valid when its token_hash matches and
    status='active' and (expires_at IS NULL OR in the future) (DB0007 §4).
    """
    if not raw_token:
        return None
    try:
        _pepper_id, pepper = token_service._active_pepper()
    except RuntimeError:
        return None
    candidate_hash = token_service._hash_token(raw_token, pepper)
    grant = db_grants.get_by_token_hash(candidate_hash)
    if grant is None:
        return _worker_grant_from_flowgate_token(raw_token)
    if not token_service._verify_hash(grant["token_hash"], candidate_hash):
        return None
    if not _worker_grant_still_valid(grant):
        return None
    if grant.get("status") != "active":
        return None
    expires_at = grant.get("expires_at")
    if expires_at:
        try:
            exp = datetime.fromisoformat(expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp < datetime.now(timezone.utc):
                return None
        except ValueError:
            return None
    if _is_worker_grant(grant) and not _reconcile_worker_grant_scopes(grant):
        return None
    return grant


def _is_worker_grant(grant: dict) -> bool:
    return str(grant.get("grant_id") or "").startswith(_WORKER_GRANT_PREFIX)


def _worker_token_for_grant(grant: dict) -> Optional[dict]:
    grant_id = str(grant.get("grant_id") or "")
    if not grant_id.startswith(_WORKER_GRANT_PREFIX):
        return None
    token_id = grant_id[len(_WORKER_GRANT_PREFIX):]
    return db_tokens.get_by_id(token_id)


def _worker_grant_still_valid(grant: dict) -> bool:
    """Worker-token grants are valid only while the backing inbox token is active."""
    if not _is_worker_grant(grant):
        return True
    token_rec = _worker_token_for_grant(grant)
    if not token_rec:
        return False
    if token_rec.get("revoked_at") or token_rec.get("consumed_at"):
        return False
    expires_at = token_rec.get("expires_at")
    if not expires_at:
        return False
    try:
        exp = datetime.fromisoformat(expires_at)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return exp >= datetime.now(timezone.utc)
    except ValueError:
        return False


def _reconcile_worker_grant_scopes(grant: dict) -> bool:
    """Keep an existing lazy worker grant aligned with the current token type policy."""
    token_rec = _worker_token_for_grant(grant)
    if not token_rec:
        return False
    scopes = _scopes_for_worker_token(token_rec)
    if not scopes and not graph_source_hooks.binding(token_rec):
        return False
    grant_id = str(grant.get("grant_id") or "")
    try:
        if db_grants.get_scopes(grant_id) != set(scopes):
            db_grants.replace_scopes(grant_id, scopes)
    except Exception as exc:
        from flowgate.infra.db.resilience import unavailable, auth_unavailable
        if unavailable(exc):
            raise auth_unavailable(exc) from exc
        return False
    return True


def _worker_grant_from_flowgate_token(raw_token: Optional[str]) -> Optional[dict]:
    """Create a remote-tool grant lazily for a normal FlowGate worker token.

    Copy mentions hand workers a single Bearer token for document reads and inbox
    submission. The remote source API stores its own grant rows for auditing, so
    the first remote call creates a grant tied to that worker token. The grant id
    embeds the token id, and _worker_grant_still_valid keeps it from outliving the
    backing token after inbox consumption or revocation.
    """
    if not raw_token:
        return None
    try:
        token_rec = token_service.verify(raw_token)
    except Exception as exc:
        from flowgate.infra.db.resilience import unavailable, auth_unavailable
        if unavailable(exc):
            raise auth_unavailable(exc) from exc
        return None

    token_id = token_rec.get("token_id")
    token_hash = token_rec.get("hash")
    project = token_rec.get("project")
    if not token_id or not token_hash or not project:
        return None

    grant_id = f"{_WORKER_GRANT_PREFIX}{token_id}"
    existing = db_grants.get_by_id(grant_id)
    if existing:
        if not _worker_grant_still_valid(existing):
            return None
        return existing if _reconcile_worker_grant_scopes(existing) else None

    scopes = _scopes_for_worker_token(token_rec)
    if not scopes and not graph_source_hooks.binding(token_rec):
        return None

    group_id = token_rec.get("group_id") or ""
    parts = group_id.split(".", 2)
    module = parts[1] if len(parts) == 3 else "default"
    try:
        grant = db_grants.create(
            {
                "grant_id": grant_id,
                "token_hash": token_hash,
                "project": project,
                "module": module,
                # G1: carry the FULL group id so source resolution can route
                # this worker to its group worktree. Legacy grants
                # keep NULL and fall back to the project branch.
                "group_id": group_id or None,
                "report_doc_id": None,
                "session_id": token_rec.get("issued_to"),
                "status": "active",
                "issued_at": token_rec.get("created_at"),
                "expires_at": token_rec.get("expires_at"),
            },
            scopes,
        )
    except Exception:
        # Another request may have created it concurrently, or storage may reject it.
        existing = db_grants.get_by_id(grant_id)
        if not existing or not _worker_grant_still_valid(existing):
            return None
        return existing if _reconcile_worker_grant_scopes(existing) else None

    # H2: mutating (T/TR/TSR) workers get their group worktree (re)guaranteed at
    # the kind judgement point — the backstop for a failed or
    # restarted H1 (decide-time) provisioning. Idempotent and never raises; on
    # failure source access simply keeps resolving to the fallback branch folder.
    if group_id and "write" in scopes and not graph_source_hooks.binding(token_rec):
        try:
            from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

            git_service.ensure_worktree(project, module, group_id)
        except Exception:
            pass
    return grant


_SCOPES_BY_KIND = {
    "read_write": ["read", "write", "grep", "remove"],
    "read": ["read", "grep"],
    "none": [],
}


def _scopes_for_worker_token(token_rec: dict) -> list[str]:
    """Map a document worker token to remote source scopes.

    D-2: the judgement itself lives in the tool registry — the same call the
    mention builders and /help/tools make — and this function only renames its answer into
    scope vocabulary. When the two judged independently (they did until now), the mention
    could advertise a tool this function then refused.

    Implementation work (T/TR/TSR) receives full CRUD. Investigation/review/design
    handoffs receive read/search only so their source-access instructions cannot
    silently override the document-level "do not modify source" scope.
    """
    from flowgate.ai.source.tools import registry as tool_registry  # lazy — import cycle

    kind, _reason = tool_registry.kind_for_token(token_rec)
    return list(_SCOPES_BY_KIND.get(kind, []))


def _worker_token_step_type_result(token_rec: dict) -> tuple[Optional[str], bool]:
    """Resolve the workflow head type and preserve whether lookup raised.

    A chat document answers for itself. Chat is auto-completed the moment it is
    created, so when a CH sits in a workflow sequence get_effective_head() already
    points at the NEXT pending slot — and if that slot is T/TR/TSR the chat token
    would inherit source write/remove, while its mention says read/search only.
    The worker acts on the mention it was given, so a CH doc_ref is pinned to its
    own type here.
    """
    doc_ref = token_rec.get("doc_ref")
    if not doc_ref:
        return None, False
    try:
        doc = db_documents.get_by_id(doc_ref)
        own_type = str(doc["type_code"]) if doc and doc.get("type_code") else None
        if own_type in _SELF_SCOPED_WORK_TYPES:
            return own_type, False
        # a Designer card node's token names its Flow's root and that Flow
        # has no v0.1 sequence. When the server recorded what the token's holder writes (the run
        # node the token was mapped to, whose card omits its instruction: the card's report), that
        # type is the step. None keeps the judgement below; a raising lookup is the `except` below.
        recorded = worker_step_type_hooks.token_step_type(token_rec)
        if recorded:
            return str(recorded), False
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            seq = db_wfseq.get_sequence_by_doc_id(doc_ref)
        if seq is not None:
            head = db_wfseq.get_effective_head(seq["id"])
            if head and head.get("type"):
                return str(head["type"]), False
        return own_type, False
    except Exception:
        return None, True


def _worker_token_step_type(token_rec: dict) -> Optional[str]:
    """Backward-compatible value-only wrapper for existing callers."""
    return _worker_token_step_type_result(token_rec)[0]


# ── ③ Path safety / ④ request validity ───────────────────────────────────────

def _present_path_fields(op: str, body: dict) -> list[str]:
    """Path-bearing input values that are *present* — for ③.

    Missing required fields are ④'s concern, so only values that exist (the key
    is present and not None) are returned here.
    """
    out: list[str] = []
    if op in _PATH_VALIDATE_SINGLE_FIELD_OPS:
        if body.get("path") is not None:
            out.append(body["path"])
    elif op == "move":
        out.extend(body[key] for key in ("source_path", "target_path") if body.get(key) is not None)
    elif op == "grep":
        if body.get("path") is not None:
            out.append(body["path"])
        if body.get("glob") is not None:
            out.append(body["glob"])
    elif op == "glob":
        if body.get("path") is not None:
            out.append(body["path"])
        if body.get("pattern") is not None:
            out.append(body["pattern"])
    return out


def _validate_paths(op: str, body: dict) -> None:
    """③ — every present path-bearing value must be root-relative & escape-free."""
    for value in _present_path_fields(op, body):
        if not is_safe_relative(value):
            raise _OpError(422)


def _require_str(body: dict, key: str, *, allow_empty: bool = False) -> str:
    val = body.get(key)
    if not isinstance(val, str):
        raise _OpError(422)
    if not allow_empty and val == "":
        raise _OpError(422)
    return val


def _validate_required(op: str, body: dict) -> None:
    """④ — required fields present & well-typed (per-operation field table)."""
    if op in {"read", "grep", "glob", "stat"}:
        _validate_ref(body)
    if op == "read":
        _require_str(body, "path")
        _validate_line_selector(body)
        _validate_max_int(body, "max_bytes")
        # same rule as max_bytes: int, not bool, not negative.
        _validate_max_int(body, "offset")
        _validate_max_int(body, "length")
        _validate_encoding(body)
    elif op == "write":
        _require_str(body, "path")
        # content is required but an empty body (empty file) is legal.
        if not isinstance(body.get("content"), str):
            raise _OpError(422)
        mode = body.get("mode")
        if mode is not None and mode not in ("create", "overwrite", "append"):
            raise _OpError(422)
        _validate_encoding(body)
        _validate_guard_fields(body)
        if mode == "create" and body.get("base_sha256") is not None:
            # create means "no file yet": there is no base to compare against.
            raise _OpError(422, details={"reason": remote_write_guard.REASON_BASE_NOT_APPLICABLE})
    elif op == "move":
        _require_str(body, "source_path")
        _require_str(body, "target_path")
    elif op == "remove":
        _require_str(body, "path")
        if body.get("recursive") is not None and not isinstance(body["recursive"], bool):
            raise _OpError(422)
    elif op == "grep":
        _require_str(body, "pattern")
        _validate_max_int(body, "max_results")
        if body.get("ignore_case") is not None and not isinstance(body["ignore_case"], bool):
            raise _OpError(422)
        # invalid regex → request form error (422)
        try:
            re.compile(body["pattern"])
        except re.error:
            raise _OpError(422)
    elif op == "glob":
        _require_str(body, "pattern")
    elif op == "patch":
        _require_str(body, "path")
        # An empty old_string would match everywhere (and at every character
        # boundary) — the one input that makes exact-match patching meaningless.
        old_string = _require_str(body, "old_string")
        if not isinstance(body.get("new_string"), str):
            raise _OpError(422)
        if body.get("replace_all") is not None and not isinstance(body["replace_all"], bool):
            raise _OpError(422)
        if old_string == body["new_string"]:
            raise _OpError(
                422,
                details={"reason": "no_op_edit"},
            )
        _validate_encoding(body)
        _validate_guard_fields(body)
    elif op == "resolve_base_dirty":
        decisions = body.get("decisions")
        if not isinstance(decisions, list) or not isinstance(body.get("complete"), bool):
            raise _OpError(422)
        if body.get("commit_message") is not None and not isinstance(body.get("commit_message"), str):
            raise _OpError(422)
        seen = set()
        for decision in decisions:
            if not isinstance(decision, dict) or not is_safe_relative(decision.get("path")):
                raise _OpError(422)
            if decision.get("action") not in {"commit", "discard"} or decision["path"] in seen:
                raise _OpError(422)
            seen.add(decision["path"])
    elif op == "stat":
        _require_str(body, "path")
    elif op == "show":
        sha = body.get("sha")
        if not _valid_commit_sha(sha):
            raise _OpError(422, details={"reason": "invalid_sha"})
    elif op in {"diff", "log", "merge_preview"}:
        path = body.get("path")
        if path is not None:
            _require_str(body, "path")
        target_ref = body.get("target_ref", "origin/main")
        if not isinstance(target_ref, str) or not _safe_target_ref(target_ref):
            raise _OpError(422)
        if op == "log":
            max_count = body.get("max_count")
            if max_count is not None and (
                not isinstance(max_count, int) or isinstance(max_count, bool) or max_count <= 0
            ):
                raise _OpError(422)
            side = body.get("side")
            if side is not None and side not in ("head", "target"):
                raise _OpError(422, details={"reason": "invalid_side"})


def _validate_max_int(body: dict, key: str) -> None:
    val = body.get(key)
    if val is None:
        return
    if not isinstance(val, int) or isinstance(val, bool) or val < 0:
        raise _OpError(422)


def _validate_guard_fields(body: dict) -> None:
    """v02gui 0015 T5 -- shape of base_sha256 / allow_* / reason (write, patch)."""
    details = remote_write_guard.validate_fields(body)
    if details is not None:
        raise _OpError(422, details=details)


# an unknown field used to be silently dropped, so a worker
# that sent start_line/end_line got the WHOLE file back (≈163KB into the tool
# result, prompt tokens 15K→72K). The per-op contract below is now explicit:
# any field outside it is a caller bug and answers 422, never a full-file read.
_ALLOWED_FIELDS: dict = {
    "read": frozenset({"path", "max_bytes", "offset", "length", "encoding", "ref",
                       "start_line", "end_line"}),
    "grep": frozenset({"pattern", "path", "glob", "ignore_case", "max_results", "ref"}),
    "glob": frozenset({"pattern", "path", "ref"}),
    "stat": frozenset({"path", "ref"}),
    "diff": frozenset({"path", "target_ref"}),
    "log": frozenset({"path", "target_ref", "max_count", "side"}),
    "show": frozenset({"sha"}),
    "merge_preview": frozenset({"target_ref"}),
    # v02gui 0015 T5: base_sha256 + the two override flags and their reason.
    "write": frozenset({"path", "content", "mode", "encoding"}) | remote_write_guard.GUARD_FIELDS,
    "patch": frozenset({"path", "old_string", "new_string", "replace_all", "encoding"})
    | remote_write_guard.GUARD_FIELDS,
    "remove": frozenset({"path", "recursive"}),
    "move": frozenset({"source_path", "target_path"}),
    # the base-dirty decision batch. Listed here so main's
    # unknown-field gate covers this op too instead of
    # falling through the `allowed is None` escape hatch.
    "resolve_base_dirty": frozenset({"decisions", "complete", "commit_message"}),
}


def _validate_allowed_fields(op: str, body: dict) -> None:
    """④ — reject unknown request fields instead of silently ignoring them."""
    allowed = _ALLOWED_FIELDS.get(op)
    if allowed is None:
        return
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise _OpError(422, details={"reason": "unknown_field", "fields": unknown})


def _validate_line_selector(body: dict) -> None:
    """the read line selector — 1-based start_line/end_line.

    Both must be positive ints with start <= end, and mixing them with the
    byte window (offset/length/max_bytes) is 422: two selectors in one request
    have no defined precedence, and ambiguity is what produced the silent
    whole-file fallback this work item removes.
    """
    start = body.get("start_line")
    end = body.get("end_line")
    if start is None and end is None:
        return
    for key, val in (("start_line", start), ("end_line", end)):
        if val is None or not isinstance(val, int) or isinstance(val, bool) or val < 1:
            raise _OpError(422, details={"reason": "invalid_line_range", "field": key})
    if start > end:
        raise _OpError(422, details={"reason": "invalid_line_range"})
    for key in ("offset", "length", "max_bytes"):
        if body.get(key) is not None:
            raise _OpError(
                422,
                details={"reason": "line_and_byte_selector", "field": key},
            )


def _validate_encoding(body: dict) -> None:
    enc = body.get("encoding")
    if enc is None:
        return
    if not isinstance(enc, str):
        raise _OpError(422)
    try:
        "".encode(enc)
    except LookupError:
        raise _OpError(422)


def _safe_target_ref(value: str) -> bool:
    """Accept a plain ref name, never an option or a rev-expression."""
    return bool(
        value
        and not value.startswith("-")
        and ".." not in value
        and "@{" not in value
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value)
    )


def _valid_commit_sha(value: object) -> bool:
    """Pure hex commit-id shape — stricter than `_safe_target_ref`,
    since a `show` sha is spliced straight into a `{sha}^{commit}` / `{sha}` argv
    element and must never be mistakable for a git option or revspec."""
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{4,64}", value))


def _validate_ref(body: dict) -> None:
    """Validate the optional committed-tree selector for read-only tools."""
    ref = body.get("ref")
    if ref is not None and (not isinstance(ref, str) or not _safe_target_ref(ref)):
        raise _OpError(422)


# ── Source-root resolution ────────────────────────────────────────────────────

def _fallback_project_root(grant: dict) -> Optional[Path]:
    """The ordinary project-branch source folder (no worktree), or None (→ 503).

    Branch comes from project_settings.branch (default 'main') — the only
    spec-available source."""
    project_id = grant.get("project")
    row = db_projects.get_by_id(project_id)
    project_name = (row.get("project_name") or "").strip() if row else ""
    if not project_name:
        return None
    settings = db_projects.get_settings(project_id)
    branch = (settings.get("branch") or "main").strip() if settings else "main"
    return src_root(project_name, branch).resolve()


def _read_worktree_expected_reasons(git_service) -> frozenset:
    """SRC_ROOT_* fallback reasons that mean an integrated group's worktree was
    *expected* but could not be resolved.

    The benign reasons are deliberately excluded: SRC_ROOT_NO_GROUP (legacy
    grant with no group context) and SRC_ROOT_INTEGRATION_OFF (project is not
    git-integrated) are ordinary fallback-first outcomes, so a read that lands on
    the base tree for either of them stays silent and untouched.
    """
    return frozenset({
        git_service.SRC_ROOT_NO_STATE,
        git_service.SRC_ROOT_UNREGISTERED,
        git_service.SRC_ROOT_NO_BRANCH,
        git_service.SRC_ROOT_NO_PROJECT_NAME,
        git_service.SRC_ROOT_DIR_MISSING,
        git_service.SRC_ROOT_DIR_BROKEN,
        git_service.SRC_ROOT_ERROR,
    })


def _attempt_source_root(grant: dict, op: str):
    token = _worker_token_for_grant(grant)
    try:
        if op in {"write", "patch", "remove", "move"}:
            # a write / remove of a stopping run's or an inactive attempt's token is refused
            # (409 graph_attempt_inactive, recorded) before its source root is resolved; reads keep their path.
            graph_source_hooks.require_writable(token, "source_" + op)
        if op == "resolve_base_dirty":
            graph_source_hooks.reject_group_source(token, op)
        return graph_source_hooks.source_root(
            token, project_id=grant.get("project"), group_id=grant.get("group_id"))
    except graph_source_hooks.GraphSourceError as exc:
        raise _OpError(409, details={"code": exc.code, **exc.details}, message=exc.message) from exc


def _resolve_src_root(grant: dict, op: str = "read") -> Optional[Path]:
    """Resolve the project source root for the grant, or None (→ 503).

    A resolve-conflict worker is bound to the root of its original merge
    session.  The grant does not duplicate that context: it is recovered from
    the backing worker token so legacy and ordinary grants retain the existing
    group-worktree/fallback behaviour.

    a grant that carries a group_id is routed to that group's git worktree
    when the project is git-integrated and the worktree is registered (the earlier implementation
    §2.2). Everything else — no group on the grant (legacy rows), no config,
    disabled integration, missing worktree — falls back to the ordinary
    project-branch folder exactly as before (fallback-first principle). Used by
    read/grep/glob; write/remove use _resolve_root_for_mutation (0205 L §2.3).

    the read path used to return the base tree with no
    self-heal and no trace, so a worker that read source in the window before its
    group worktree was provisioned (the first-group timing gap, the review)
    silently read `main` and began editing on top of that state — the very
    "it keeps working on the main branch" symptom of the regression. Reads must NEVER be blocked (that
    would break legacy and non-integrated access), but when an integrated group
    falls back for a reason that means the worktree was *expected*, we now mirror
    the write gate: one synchronous ensure_worktree self-heal retry, and if it is
    still unresolved a warning is logged so this is no longer the one traceless
    fallback path. Benign fallbacks (legacy grant / integration off) stay silent.
    """
    attempt_root = _attempt_source_root(grant, op)
    if attempt_root is not None:
        return attempt_root
    project_id = grant.get("project")
    group_id = grant.get("group_id")
    token_rec = _worker_token_for_grant(grant)
    merge_id = token_rec.get("merge_id") if token_rec else None
    if token_rec and token_rec.get("action_scope") == "resolve_conflict" and merge_id:
        try:
            from flowgate.delivery.gate.merge import review as git_service
            # a branch merge's token has no group — its root is the attempt's
            # managed workspace, addressed by project.
            owner_group, owner_project = git_service.merge_session_owner_args(
                merge_id, str(token_rec.get("group_id") or group_id),
            )
            if owner_project:
                if owner_project != (token_rec.get("project") or project_id):
                    raise ValueError("resolve token project does not own this merge")
                return git_service.resolve_conflict_src_root(None, int(merge_id), project_id=owner_project)
            return git_service.resolve_conflict_src_root(str(token_rec.get("group_id") or group_id), int(merge_id))
        except Exception as exc:
            raise _OpError(404, details={"reason": "conflict_session_not_found"}) from exc
    if not group_id:
        # resolve_base_dirty deliberately has no group; its source tools depend on
        # this project-root fallback as well as legacy pre-group tokens.
        return _fallback_project_root(grant)   # legacy grant — silent fallback
    try:
        from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

        wt, reason = git_service.effective_src_root_ex(project_id, group_id)
        if wt is not None:
            return wt
        if reason in _read_worktree_expected_reasons(git_service):
            # Provisioning-timing window: one self-heal retry (symmetric with
            # _resolve_root_for_mutation), then re-resolve. ensure_worktree is
            # idempotent and never raises fatally; on failure we keep serving the
            # base tree so the read still succeeds.
            module = grant.get("module") or "default"
            try:
                if git_service.ensure_worktree(
                    project_id, module, group_id, trigger="remote_read_retry"
                ) == "ok":
                    wt = git_service.effective_src_root(project_id, group_id)
                    if wt is not None:
                        return wt
            except Exception:
                pass
            _logger.warning(
                "remote read fell back to base tree for group %s (op=%s, "
                "reason=%s) — worktree expected but unresolved after self-heal; "
                "serving base checkout (read not blocked)",
                group_id, op, reason,
            )
    except Exception:
        pass  # resolution problems must never break the fallback path
    return _fallback_project_root(grant)


def _mutation_block_message(
    op: str, group_id: str, cause: str, blocking_group_id: Optional[str],
    provision_error: Optional[str],
) -> str:
    """Human-readable reason a write/remove was blocked (0205 P scenario 5)."""
    if cause == "merge_conflict_open":
        why = f"unresolved merge of group '{blocking_group_id}'"
    elif cause == "provision_failed":
        why = f"worktree provisioning failed: {provision_error}"
    else:
        why = "worktree missing"
    return (
        f"git worktree unavailable for group '{group_id}' — {op} blocked (cause: {why})"
    )


def _resolve_root_for_mutation(grant: dict, op: str) -> Optional[Path]:
    """Source root for a write/remove, with the silent base fallback REMOVED
    (0205 L §2.3 / P scenario 5).

    A worker whose group worktree is unavailable used to have its edits land in
    the base checkout — outside git management — which is exactly how the 0203
    tangle spread. Now the write is REJECTED (409) with the blocking cause, after
    one synchronous self-heal ensure_worktree retry. Legacy grants (no group_id)
    and non-integrated projects still fall back, unchanged.
    """
    attempt_root = _attempt_source_root(grant, op)
    if attempt_root is not None:
        return attempt_root
    project_id = grant.get("project")
    group_id = grant.get("group_id")
    if not group_id:
        # resolve_base_dirty deliberately has no group; mutation routing depends on
        # this project-root fallback as well as legacy pre-group tokens.
        return _fallback_project_root(grant)   # legacy grant — unchanged

    from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle
    from flowgate.delivery.gate.repository import git_integration as db_git

    try:
        claim = git_service.get_branch_merge_group_claim(group_id)
    except Exception as exc:
        raise _OpError(
            500,
            details={"group_id": group_id, "cause": "branch_merge_claim_query_failed", "error": str(exc)},
            message=f"failed to query branch merge claim for group '{group_id}': {exc}",
        ) from exc
    if claim is not None:
        if not (grant and grant.get("action_scope") == "resolve_conflict" and str(grant.get("merge_id")) == str(claim.get("merge_id"))):
            raise _OpError(
                409,
                details={
                    "group_id": group_id, "cause": "branch_merge_claim_active",
                    "claim": claim,
                },
                message=f"git worktree for group '{group_id}' has an active branch merge claim — mutation blocked",
            )

    wt = git_service.effective_src_root(project_id, group_id)
    if wt is not None:
        return wt

    cfg = db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        return _fallback_project_root(grant)   # non-integrated project — unchanged

    # Self-heal: one synchronous ensure_worktree retry (WRITE_GATE_PROVISION_RETRY=1).
    module = grant.get("module") or "default"
    try:
        if git_service.ensure_worktree(
            project_id, module, group_id, trigger="remote_write_retry"
        ) == "ok":
            wt = git_service.effective_src_root(project_id, group_id)
            if wt is not None:
                return wt
    except Exception:
        pass

    # Still unavailable — reject with the cause (priority: open session, then a
    # recorded provisioning failure, else a bare missing worktree).
    session = git_service.open_merge_session_of_project(project_id)
    state = db_git.get_state(group_id)
    provision_error = state.get("provision_error") if state else None
    if session is not None:
        cause, blocking = "merge_conflict_open", session.get("group_id")
    elif provision_error:
        cause, blocking = "provision_failed", None
    else:
        cause, blocking = "worktree_missing", None
    raise _OpError(
        409,
        details={
            "group_id": group_id, "cause": cause,
            "blocking_group_id": blocking, "provision_error": provision_error,
        },
        message=_mutation_block_message(op, group_id, cause, blocking, provision_error),
    )


# ── ⑤ Execution ───────────────────────────────────────────────────────────────

def _execute(op: str, body: dict, root: Path, grant: Optional[dict] = None) -> tuple[dict, Optional[int]]:
    """Run the operation. Returns (response_extra_fields, bytes_processed)."""
    if body.get("ref") is not None:
        committed = {"read": _exec_ref_read, "grep": _exec_ref_grep, "glob": _exec_ref_glob, "stat": _exec_ref_stat}
        if op in committed:
            return committed[op](body, root)
    if op == "read":
        return _exec_read(body, root)
    if op == "diff":
        return _exec_diff(body, root)
    if op == "log":
        return _exec_log(body, root)
    if op == "show":
        return _exec_show(body, root)
    if op == "merge_preview":
        return _exec_merge_preview(body, root)
    if op == "write":
        return _exec_write(body, root)
    if op == "move":
        return _exec_move(body, root)
    if op == "remove":
        return _exec_remove(body, root)
    if op == "grep":
        return _exec_grep(body, root)
    if op == "glob":
        return _exec_glob(body, root)
    if op == "patch":
        return _exec_patch(body, root)
    if op == "stat":
        return _exec_stat(body, root)
    if op == "resolve_base_dirty":
        return _exec_resolve_base_dirty(body, grant or {})
    raise _OpError(422)  # unreachable (op validated earlier)


_RUN_LEDGER_OPS = frozenset({"write", "patch", "move", "remove"})


def _execute_recorded(op: str, body: dict, root: Path, grant: Optional[dict],
                      token: Optional[dict]) -> tuple[dict, Optional[int]]:
    """:func:`_execute`, with a source mutation noted for the run that made it.

    A chat run's "run change" lists only the writes made with that run's own token
    (``run_source_ledger``), never what other runs changed in the shared worktree.
    """
    if op not in _RUN_LEDGER_OPS:
        return _execute(op, body, root, grant)
    from flowgate.ai.invoke import run_source_ledger

    if not run_source_ledger.active():
        return _execute(op, body, root, grant)
    paths = [body.get("source_path"), body.get("target_path")] if op == "move" else [body.get("path")]
    with run_source_ledger.recording(token, root, paths):
        return _execute(op, body, root, grant)


def _exec_resolve_base_dirty(body: dict, grant: dict) -> tuple[dict, Optional[int]]:
    """Validate the complete decision batch before applying any base-checkout change.

    Holds the base checkout's B for the whole call (baseline capture through
    discard/commit) and hands it to base_revert/base_commit via `_holder`, instead of
    the previous three independently locked calls (project_git_status has none,
    base_revert/base_commit each took and released their own) that left a race window
    where a concurrent git operation could change the dirty set between baseline and
    application, or between discard and commit. 0669 unit 9a (D §7 "base dirty-state cleanup"):
    B replaced the project mutex; a refusal is the old 409 git_busy, nothing is queued."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.locks import manager as locks
    project_id = str(grant.get("project") or "")
    token = _worker_token_for_grant(grant) or {}
    if token.get("action_scope") != "resolve_base_dirty" or not project_id:
        raise _OpError(403)
    decisions = body["decisions"]
    paths = [str(item["path"]) for item in decisions]
    commit_paths = [str(item["path"]) for item in decisions if item["action"] == "commit"]
    discard_paths = [str(item["path"]) for item in decisions if item["action"] == "discard"]
    message = (body.get("commit_message") or "").strip()
    if commit_paths and body["complete"] and not message:
        raise _OpError(422, details={"reason": "commit_message_required"})

    lock_ctx = locks.current_context() or locks.new_context("req")
    lock = locks.acquire("B", project_id, holder_kind="base_mutation", ctx=lock_ctx)
    if not lock.ok:
        raise _OpError(409, details={"reason": "git_busy", **locks.outcome_details(lock)})
    holder = lock.lock_key
    try:
        baseline = list((((git_service.project_git_status(project_id).get("status") or {})
                         .get("base_dirty") or {}).get("files") or []))
        baseline_set = set(baseline)
        if any(path not in baseline_set for path in paths):
            raise _OpError(422, details={"reason": "path_not_dirty"})
        if discard_paths:
            git_service.base_revert(project_id, discard_paths, _holder=holder)
        remaining = [path for path in baseline if path not in paths]
        if not body["complete"]:
            return {"status": "partial", "remaining": remaining, "commit": None}, None
        if remaining:
            return {"status": "dirty", "remaining": remaining, "commit": None}, None
        commit = None
        if commit_paths:
            result = git_service.base_commit(project_id, message, commit_paths, _holder=holder)
            commit = (result.get("result") or {}).get("commit")
        return {"status": "resolved", "remaining": [], "commit": commit}, None
    except _OpError:
        raise
    except Exception as exc:
        if getattr(exc, "status_code", None) == 409:
            raise _OpError(409, details={"reason": "git_busy"}) from exc
        raise
    finally:
        if lock_ctx.find_held(holder) is not None:
            locks.release(lock_ctx, holder)


def _default_target_ref(grant: dict, root: Path) -> str:
    """an omitted ``target_ref``
    compares against the token group's work base -- the same start point
    update-from-base and new worktrees use -- not a hard-coded ``origin/main``.
    A project-level token keeps the project base meaning.  ``origin/main`` remains
    only as the last resort for a non-Git context."""
    from flowgate.delivery.gate.merge import review as git_service
    try:
        project_id = grant.get("project")
        group_id = grant.get("group_id")
        ref = None
        if project_id and group_id:
            ref = git_service.resolve_group_work_base_ref(project_id, group_id)
        if not ref and project_id:
            cfg = git_service.db_git.get_config(project_id)
            if cfg and cfg.get("enabled"):
                ref = (cfg.get("base_branch") or "main").strip() or "main"
        if ref:
            candidate = git_service._worktree_start_point(root, ref)
            if _safe_target_ref(candidate):
                return candidate
    except Exception:
        logging.getLogger(__name__).warning("default target_ref resolution failed", exc_info=True)
    return "origin/main"


def _merge_base(root: Path, target_ref: str) -> str:
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(["merge-base", "HEAD", target_ref], cwd=root)
    merge_base = (proc.stdout or "").strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", merge_base):
        raise _OpError(503, details={"reason": "git_error"}, message="git merge-base failed")
    return merge_base


def _rev_parse(root: Path, ref: str) -> str:
    """Resolve a single ref to its full commit sha (the earlier implementation(b))."""
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(["rev-parse", ref], cwd=root)
    value = (proc.stdout or "").strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", value):
        raise _OpError(503, details={"reason": "git_error"}, message="git rev-parse failed")
    return value


def _exec_diff(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    merge_base = _merge_base(root, target_ref)
    args = ["diff", merge_base, target_ref, "--"]
    if body.get("path") is not None:
        args.append(body["path"])
    proc = git_service._run_git(args, cwd=root)
    if proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff failed")
    raw = (proc.stdout or "").encode("utf-8")
    truncated = len(raw) > _MAX_DIFF_BYTES
    patch = raw[:_MAX_DIFF_BYTES].decode("utf-8", errors="replace")
    return {
        "merge_base": merge_base, "target_ref": target_ref, "patch": patch,
        "returned_bytes": len(patch.encode("utf-8")), "truncated": truncated,
    }, len(patch.encode("utf-8"))


def _exec_log(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(a): `side` selects which end of the merge-base range is
    walked. `target` (default, unchanged) is `merge_base..target_ref`; `head` is
    the symmetric `merge_base..HEAD` — the authorized group worktree's own
    branch-only history that `target` can never see.
    """
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    side = body.get("side") or "target"
    merge_base = _merge_base(root, target_ref)
    requested = body.get("max_count")
    limit = min(requested or _MAX_LOG_COUNT, _MAX_LOG_COUNT)
    range_end = "HEAD" if side == "head" else target_ref
    args = ["log", "--format=%H%x00%s", f"--max-count={limit + 1}", f"{merge_base}..{range_end}", "--"]
    if body.get("path") is not None:
        args.append(body["path"])
    proc = git_service._run_git(args, cwd=root)
    if proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git log failed")
    rows = [line for line in (proc.stdout or "").splitlines() if line]
    truncated = len(rows) > limit
    commits = []
    for row in rows[:limit]:
        sha, sep, subject = row.partition("\x00")
        if not sep:
            raise _OpError(503, details={"reason": "git_error"}, message="git log output invalid")
        commits.append({"sha": sha, "subject": subject})
    return {
        "merge_base": merge_base, "target_ref": target_ref, "side": side,
        "commits": commits, "total": len(commits), "truncated": truncated,
    }, len((proc.stdout or "").encode("utf-8"))


def _exec_show(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(b): individual commit inspection — metadata, per-file
    stat and a bounded patch — for a `sha` already confirmed to be a real commit
    object in this repository. `cat-file -e`/`show`/`diff-tree` are read-only;
    none of them touch HEAD, the index or the working tree.
    """
    from flowgate.delivery.gate.merge import review as git_service

    sha = body["sha"]
    exists = git_service._run_git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=root)
    if exists.returncode != 0:
        raise _OpError(404, details={"reason": "not_found", "sha": sha})

    meta = git_service._run_git(
        ["show", "-s", "--format=%H%x00%P%x00%an%x00%ae%x00%aI%x00%s", sha], cwd=root,
    )
    if meta.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git show failed")
    fields = (meta.stdout or "").rstrip("\n").split("\x00")
    if len(fields) != 6:
        raise _OpError(503, details={"reason": "git_error"}, message="git show output invalid")
    full_sha, parents_raw, author_name, author_email, author_date, subject = fields
    parents = parents_raw.split() if parents_raw else []

    numstat = git_service._run_git(
        ["diff-tree", "--root", "--no-commit-id", "--numstat", "-r", sha], cwd=root,
    )
    if numstat.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree numstat failed")
    files = []
    for line in (numstat.stdout or "").splitlines():
        if not line:
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree numstat output invalid")
        ins_raw, del_raw, file_path = parts
        insertions = None if ins_raw == "-" else int(ins_raw)
        deletions = None if del_raw == "-" else int(del_raw)
        files.append({"path": file_path, "insertions": insertions, "deletions": deletions})

    patch_proc = git_service._run_git(["diff-tree", "--root", "-p", "--no-commit-id", "-r", sha], cwd=root)
    if patch_proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree patch failed")
    raw = (patch_proc.stdout or "").encode("utf-8")
    truncated = len(raw) > _MAX_DIFF_BYTES
    patch = raw[:_MAX_DIFF_BYTES].decode("utf-8", errors="replace")

    return {
        "sha": full_sha,
        "parents": parents,
        "author_name": author_name,
        "author_email": author_email,
        "author_date": author_date,
        "subject": subject,
        "files": files,
        "patch": patch,
        "returned_bytes": len(patch.encode("utf-8")),
        "truncated": truncated,
    }, len(patch.encode("utf-8"))


def _exec_merge_preview(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(b): read-only 3-way merge preview of the authorized group
    worktree's HEAD onto target_ref, via `git merge-tree --write-tree` (git 2.38+).

    This never touches HEAD, the index or the working tree. It may write loose
    objects (the candidate merge tree, and any newly merged blobs) to the object
    database, but none of them are reachable through any ref/HEAD/index/working
    tree, so this is not a violation of the read-only contract (the earlier implementation(b)
    final paragraph) -- the tests here prove HEAD/index/working-tree invariance,
    not "no object was created".

    `--merge-base` is passed explicitly (fixed to the same merge_base `_merge_base`
    already computed) so the response's `merge_base` field always matches what
    merge-tree actually used, even in a criss-cross history where merge-tree could
    otherwise pick a different base on its own. The returned `merge_tree` is the
    candidate merge tree oid and can be used as the `ref` for read/grep/glob.
    """
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    merge_base = _merge_base(root, target_ref)
    head_sha = _rev_parse(root, "HEAD")
    target_sha = _rev_parse(root, target_ref)

    proc = git_service._run_git(
        ["merge-tree", "--write-tree", "--name-only", "--merge-base", merge_base, head_sha, target_sha],
        cwd=root,
    )
    if proc.returncode not in (0, 1):
        raise _OpError(503, details={"reason": "git_error"}, message="git merge-tree failed")
    clean = proc.returncode == 0

    # exit 0 (clean): stdout is a single tree-oid line, nothing else.
    # exit 1 (conflict): stdout is TWO blank-line-separated sections -- the first
    # is the tree oid followed by the conflicted file paths (--name-only puts
    # them on their own lines, still inside the first section, no blank line
    # before the file list); the second is human-readable Auto-merging/CONFLICT
    # messages. Verified directly against this machine's git 2.52.0:
    # a single- and a two-file conflict both come back as
    # "<oid>\n<path1>[\n<path2>...]\n\nAuto-merging ...\nCONFLICT ...".
    first_section = (proc.stdout or "").split("\n\n", 1)[0]
    section_lines = first_section.splitlines()
    merge_tree = section_lines[0] if section_lines else ""
    conflicts = [] if clean else section_lines[1:]

    truncated = len(conflicts) > _MAX_CONFLICT_FILES
    if truncated:
        conflicts = conflicts[:_MAX_CONFLICT_FILES]

    stdout_bytes = (proc.stdout or "").encode("utf-8")
    return (
        {
            "clean": clean,
            "merge_base": merge_base,
            "head": head_sha,
            "target_ref": target_ref,
            "target_sha": target_sha,
            "merge_tree": merge_tree,
            "conflicts": conflicts,
            "truncated": truncated,
        },
        len(stdout_bytes),
    )


# ── Byte/EOL helpers shared by read · patch · stat ───────────

def _detect_dominant_eol(sample: bytes) -> str:
    """'lf' / 'crlf' / 'mixed' / 'none' for a byte sample.

    patch (the CRLF retry decision, the plan) and stat (its `eol` field) must
    share ONE definition — two private variants produce the contradiction "patch
    retried because the file is crlf, but stat reports mixed".
    """
    crlf = sample.count(b"\r\n")
    lone_lf = sample.count(b"\n") - crlf
    if crlf and lone_lf:
        return "mixed"
    if crlf:
        return "crlf"
    if lone_lf:
        return "lf"
    return "none"


def _contains_only_lf_newline(text: str) -> bool:
    return "\n" in text and "\r\n" not in text


def _is_utf8_encoding(encoding: str) -> bool:
    """True for the UTF-8 family, where the continuation-byte rule below holds.

    Other multi-byte encodings (UTF-16 …) are left unadjusted — the earlier implementation DEFERRED.
    """
    try:
        return codecs.lookup(encoding).name in ("utf-8", "utf-8-sig")
    except LookupError:
        return False


def _utf8_sequence_len(byte: int) -> int:
    """Bytes in the UTF-8 sequence this lead byte starts, or 0 if not a lead byte."""
    if byte < 0x80:
        return 1
    if 0xC0 <= byte < 0xE0:
        return 2
    if 0xE0 <= byte < 0xF0:
        return 3
    if 0xF0 <= byte < 0xF8:
        return 4
    return 0  # continuation byte (0x80–0xBF) or invalid lead


def _leading_continuation_len(raw: bytes) -> int:
    i = 0
    while i < len(raw) and 0x80 <= raw[i] < 0xC0:
        i += 1
    return i


def _trim_incomplete_trailing_sequence(raw: bytes) -> bytes:
    """Drop a multi-byte sequence the window cut in half, so the caller can
    re-read it whole from `offset + returned_bytes`."""
    for k in (1, 2, 3):
        if len(raw) < k:
            break
        seq_len = _utf8_sequence_len(raw[len(raw) - k])
        if seq_len > k:
            return raw[: len(raw) - k]
    return raw


def _slice_by_lines(text: str, start_line: int, end_line: int) -> tuple[str, int, int, int, bool]:
    """1-based inclusive line window over already-decoded text.

    Slicing AFTER decoding (rather than the byte-window's slice-then-decode) means
    a line selector never has to fix up a UTF-8 sequence the window cut in half —
    the decode already happened on the whole file.

    Returns (content, returned_start_line, returned_end_line, total_lines, eof).
    An empty result (start_line past EOF, or an empty file) reports an empty
    range (returned_end_line == returned_start_line - 1) with eof=True, the same
    "past EOF is empty, not an error" rule the byte window uses.
    """
    lines = text.splitlines(keepends=True)
    total_lines = len(lines)
    if total_lines == 0 or start_line > total_lines:
        return "", start_line, start_line - 1, total_lines, True
    returned_end = min(end_line, total_lines)
    content = "".join(lines[start_line - 1:returned_end])
    return content, start_line, returned_end, total_lines, returned_end >= total_lines


def _exec_read(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """byte window (`offset`/`length`) on top of the original read.

    `offset`/`length` absent → byte-identical to the previous behaviour, plus the
    three new report-only fields (`offset`/`returned_bytes`/`eof`).

    `start_line`/`end_line` is a second, mutually-exclusive selector
    (enforced by `_validate_line_selector`) — a request carrying it never falls
    through to the byte-window/legacy branches below, which is what used to hand
    the AI worker a whole 196KB file for a 50-line request.
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)  # symlink/realpath escape (③ category)
    if not target.is_file():
        raise _OpError(404)
    size = target.stat().st_size
    encoding = body.get("encoding") or "utf-8"
    start_line = body.get("start_line")
    if start_line is not None:
        end_line = body["end_line"]
        if size > _MAX_READ_BYTES:
            raise _OpError(413)
        raw_all = target.read_bytes()
        text = raw_all.decode(encoding, errors="replace")
        content, returned_start, returned_end, total_lines, eof = _slice_by_lines(text, start_line, end_line)
        returned_bytes = len(content.encode(encoding))
        return (
            {
                "path": body["path"],
                "content": content,
                "encoding": encoding,
                "size": size,
                "start_line": start_line,
                "end_line": end_line,
                "returned_start_line": returned_start,
                "returned_end_line": returned_end,
                "total_lines": total_lines,
                "returned_bytes": returned_bytes,
                "eof": eof,
                "truncated": not eof,
                # v02gui 0015 T5 (NR a/e): what the disk holds, and whether
                # decoding replaced bytes with U+FFFD anywhere in the file.
                "source_sha256": (
                    remote_write_guard.sha256_hex(raw_all)
                    if size <= remote_write_guard.HASH_LIMIT_BYTES else None
                ),
                "transformed": remote_write_guard.is_transformed(raw_all, encoding),
            },
            returned_bytes,
        )
    max_bytes = body.get("max_bytes")
    length = body.get("length")
    offset = body.get("offset") or 0

    window_start = min(offset, size)   # past EOF → empty window, not an error (§8)
    if offset == 0 and length is None and max_bytes is None:
        # Legacy call: the 413 guard still judges the WHOLE file, exactly as before.
        if size > _MAX_READ_BYTES:
            raise _OpError(413)
        window_size = size
    else:
        bounds = [v for v in (length, max_bytes) if v is not None]
        window_size = min(bounds) if bounds else size - window_start
        # the guard now measures the effective WINDOW, so a 200MB file
        # can be walked in slices. Intended behaviour change — a max_bytes above
        # 100MB used to skip the guard entirely and now raises 413.
        if window_size > _MAX_READ_BYTES:
            raise _OpError(413)

    to_read = max(min(window_start + window_size, size) - window_start, 0)
    with open(target, "rb") as fh:
        if window_start:
            fh.seek(window_start)
        raw = fh.read(to_read)

    # Report the offset as requested (echoes an out-of-range offset back);
    # only the character-boundary correction moves it.
    adj_start = offset
    if _is_utf8_encoding(encoding):
        if window_start > 0:
            skipped = _leading_continuation_len(raw)
            adj_start += skipped
            raw = raw[skipped:]
        # Only trim when more of the file follows. At EOF the trailing bytes are
        # all there is, and dropping them would leave eof=False forever — the
        # caller's walk would never terminate.
        if adj_start + len(raw) < size:
            raw = _trim_incomplete_trailing_sequence(raw)

    content = raw.decode(encoding, errors="replace")
    returned_bytes = len(raw)
    consumed = adj_start + returned_bytes
    return (
        {
            "path": body["path"],
            "content": content,
            "encoding": encoding,
            "size": size,
            "offset": adj_start,
            "returned_bytes": returned_bytes,
            "eof": consumed >= size,
            "truncated": consumed < size,
            # v02gui 0015 T5: whole-file sha256 (None above HASH_LIMIT_BYTES) and whether
            # THIS window's decode replaced bytes with U+FFFD.
            "source_sha256": remote_write_guard.file_sha256(target, size),
            "transformed": remote_write_guard.is_transformed(raw, encoding),
        },
        returned_bytes,
    )


def _atomic_write_bytes(target: Path, data: bytes, mode: Optional[int] = None) -> None:
    """Write via a sibling temp file + os.replace, so a crash mid-write can never
    leave the original half-written.

    The replacement is a brand-new file, so the original's permission bits are
    carried over explicitly — otherwise patching an executable script would
    silently drop its +x.
    """
    with document_write_ports.write_paths([target, target.with_name(target.name + ".flowgate-patch.tmp")]):
        tmp = target.with_name(target.name + ".flowgate-patch.tmp")
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if mode is not None:
                try:
                    os.chmod(tmp, mode)
                except OSError:
                    pass   # best-effort (no-op on Windows) — never fail the patch for this
            os.replace(tmp, target)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise


def _exec_patch(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """exact-match partial edit.

    Line-numbered patching silently edits the wrong place once an earlier change
    shifts the file, and still answers 200. So: exact match only, 0 hits → 404,
    2+ hits without replace_all → 409, and nothing is written in either case.
    Untouched bytes are never rewritten, which is what keeps a CRLF file from
    turning into a whole-file diff the way full-overwrite `write` did.
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    if not target.exists():
        raise _OpError(404, details={"reason": "file_not_found", "path": body["path"]})
    if target.is_dir():
        raise _OpError(404, details={"reason": "not_a_file", "path": body["path"]})
    if not target.is_file():
        raise _OpError(404, details={"reason": "file_not_found", "path": body["path"]})

    encoding = body.get("encoding") or "utf-8"
    replace_all = bool(body.get("replace_all"))
    old_string = body["old_string"]
    new_string = body["new_string"]   # ④ already guaranteed old != new

    original_mode = target.stat().st_mode
    with open(target, "rb") as fh:
        raw_bytes = fh.read()
    try:
        # strict, never errors="replace": a lenient decode would write U+FFFD back
        # over the untouched part of the file and corrupt the original.
        text = raw_bytes.decode(encoding)
    except (UnicodeDecodeError, ValueError):
        raise _OpError(422, details={"reason": "not_text", "path": body["path"]})

    # v02gui 0015 T5 (a): the caller's base must still be what is on disk.
    if body.get("base_sha256") is not None:
        _raise_on_base_mismatch(body, remote_write_guard.sha256_hex(raw_bytes))

    eol = _detect_dominant_eol(raw_bytes)
    match_count = text.count(old_string)
    eol_normalized = False

    # 2nd pass: a CRLF file with an old_string copied as LF. Skipped
    # for 'mixed' files, where guessing which newline was meant is not safe.
    if match_count == 0 and eol == "crlf" and _contains_only_lf_newline(old_string):
        alt_old = old_string.replace("\n", "\r\n")
        alt_count = text.count(alt_old)
        if alt_count > 0:
            old_string = alt_old
            new_string = new_string.replace("\n", "\r\n")
            match_count = alt_count
            eol_normalized = True

    if match_count == 0:
        raise _OpError(
            404,
            details={"reason": "no_match", "match_count": 0, "path": body["path"]},
        )
    if match_count >= 2 and not replace_all:
        raise _OpError(
            409,
            details={
                "reason": "multiple_matches",
                "match_count": match_count,
                "path": body["path"],
            },
        )

    if replace_all:
        new_text = text.replace(old_string, new_string)
        replacements = match_count
    else:
        new_text = text.replace(old_string, new_string, 1)
        replacements = 1

    try:
        new_bytes = new_text.encode(encoding, errors="strict")
    except UnicodeError:
        # new_string cannot be represented in the file's encoding — same 422 the
        # write op returns for the identical situation.
        raise _OpError(422)
    if len(new_bytes) > _MAX_WRITE_BYTES:
        raise _OpError(413)

    # v02gui 0015 T5 (c)(e): judge the whole-line change, not just new_string, so a
    # masked value spliced into the middle of a line is seen with its line head.
    override = _judge_content(body, "patch", text, new_text)

    # All-or-nothing: match, replace and encode all succeeded, so this is the one
    # and only touch of the disk.
    _atomic_write_bytes(target, new_bytes, original_mode)

    extra = {
        "path": body["path"],
        "replacements": replacements,
        "size_before": len(raw_bytes),
        "size_after": len(new_bytes),
        "bytes_written": len(new_bytes),
        "encoding": encoding,
        "eol": eol,
        "eol_normalized": eol_normalized,
    }
    _add_write_report(extra, body["path"], new_bytes, encoding, override)
    return extra, len(new_bytes)


def _exec_stat(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """existence/kind/size/mtime/EOL without the content.

    Absence answers 200 with exists=false, the one deliberate exception to the
    pipeline's "target missing → 404": the whole point of stat is to report "not
    there", and 404 would force every caller into exception handling and blur the
    line against a permission or path error. An *unsafe* path is still 422 —
    "unsafe path" is not "path that does not exist" (§9.2).
    """
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)

    absent = {
        "path": body["path"], "exists": False, "type": None,
        "size": None, "mtime": None, "eol": None, "binary": None,
    }
    if not target.exists():
        return absent, None

    try:
        st = target.stat()
    except OSError:
        return absent, None
    mtime_iso = datetime.fromtimestamp(st.st_mtime, _JST).isoformat(timespec="seconds")

    if target.is_dir():
        return (
            {
                "path": body["path"], "exists": True, "type": "dir",
                "size": None, "mtime": mtime_iso, "eol": None, "binary": None,
            },
            None,
        )
    if not target.is_file():
        return (
            {
                "path": body["path"], "exists": True, "type": "other",
                "size": None, "mtime": mtime_iso, "eol": None, "binary": None,
            },
            None,
        )

    with open(target, "rb") as fh:
        sample = fh.read(_STAT_SAMPLE_BYTES)
    binary = b"\x00" in sample
    return (
        {
            "path": body["path"],
            "exists": True,
            "type": "file",
            "size": st.st_size,
            "mtime": mtime_iso,
            "eol": None if binary else _detect_dominant_eol(sample),
            "binary": binary,
        },
        None,   # bytes_processed always NULL — stat does not return content
    )


def _exec_write(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    mode = body.get("mode") or "overwrite"
    encoding = body.get("encoding") or "utf-8"
    try:
        data = body["content"].encode(encoding, errors="strict")
    except UnicodeError:
        # content cannot be represented in the requested narrow encoding (e.g. ascii) → request validity error (④).
        # Surface as 422 to preserve the the plan envelope + ⑥ history contract (prevents a bare 500 leak).
        raise _OpError(422)
    if len(data) > _MAX_WRITE_BYTES:
        raise _OpError(413)

    existed = target.exists()
    if mode == "create" and existed:
        raise _OpError(409)

    with document_write_ports.write_paths([target]):
        # v02gui 0015 T5: read the original under the same lock the write takes, so
        # the base check and the content judgement see exactly what gets replaced.
        original = target.read_bytes() if existed and target.is_file() else None
        if body.get("base_sha256") is not None:
            _raise_on_base_mismatch(
                body, remote_write_guard.sha256_hex(original) if original is not None else None
            )
        if mode == "append":
            # Appended text has no removed line to pair with: only (e) applies.
            override = _judge_content(body, "write", None, body["content"])
        else:
            old_text = (
                remote_write_guard.decode_for_compare(original, encoding)
                if original is not None else None
            )
            override = _judge_content(body, "write", old_text, body["content"])

        target.parent.mkdir(parents=True, exist_ok=True)
        file_mode = "ab" if mode == "append" else "wb"
        with open(target, file_mode) as fh:
            fh.write(data)

        created = not existed
        stored = (original or b"") + data if mode == "append" else data
        extra = {
            "path": body["path"],
            "bytes_written": len(data),
            "created": created,
        }
        _add_write_report(extra, body["path"], stored, encoding, override)
        return extra, len(data)


def _raise_on_base_mismatch(body: dict, current_sha256: Optional[str]) -> None:
    details = remote_write_guard.base_mismatch(body, current_sha256)
    if details is not None:
        raise _OpError(409, details={**details, "path": body["path"]})


def _judge_content(body: dict, op: str, old_text: Optional[str], new_text: str) -> Optional[dict]:
    """(c)+(e): refuse with 422, or return the override report (audit-logged here)."""
    refusal, override = remote_write_guard.judge(body, old_text, new_text)
    if refusal is not None:
        raise _OpError(422, details={**refusal, "path": body["path"]})
    if override is not None:
        # Audit trail of an accepted override. Line numbers only: the removed line
        # may be the very secret a masking layer hid.
        _logger.warning(
            "remote %s content guard overridden: path=%s findings=%s reason=%r",
            op, body["path"], override["overridden"], override["reason"],
        )
    return override


def _add_write_report(extra: dict, path: str, stored: bytes, encoding: str,
                      override: Optional[dict]) -> None:
    """sha256 of the stored file (chain it as the next base_sha256), the (f) syntax
    check and any accepted override -- all report-only."""
    extra["sha256"] = (
        remote_write_guard.sha256_hex(stored)
        if len(stored) <= remote_write_guard.HASH_LIMIT_BYTES else None
    )
    check = remote_write_guard.post_write_check(path, stored, encoding)
    if check is not None:
        extra["post_write_check"] = check
    if override is not None:
        extra["content_guard"] = override


def _clear_readonly_and_retry(func, path, _exc_info) -> None:
    """Retry hook for ``shutil.rmtree`` and single deletes — clear the read-only bit and try again.

    : object files git has just created are read-only, so ``os.remove`` raises
    PermissionError. Python's standard idiom is to grant permission and call again, and that
    alone removed the 21 files that "would never delete" in this incident.
    """
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _delete_file(target: Path) -> None:
    """Delete even when read-only; if still blocked, answer with 'retrying will not help'."""
    with document_write_ports.write_paths([target]):
        try:
            os.remove(target)
        except PermissionError:
            try:
                _clear_readonly_and_retry(os.remove, str(target), None)
            except OSError:
                raise _OpError(409, details={"reason": "path_locked"})


def _delete_tree(target: Path) -> int:
    """Delete a whole directory and return how many files were removed."""
    with document_write_ports.write_paths([], trees=[target]):
        count = sum(1 for path in target.rglob("*") if path.is_file())
        failures: list[str] = []

        def _on_error(func, path, exc_info):
            try:
                _clear_readonly_and_retry(func, path, exc_info)
            except OSError:
                failures.append(str(path))

        # Python 3.12+ deprecates onerror in favour of onexc. The handler ignores the third argument.
        if sys.version_info >= (3, 12):
            shutil.rmtree(str(target), onexc=_on_error)
        else:
            shutil.rmtree(str(target), onerror=_on_error)
        if failures:
            raise _OpError(409, details={"reason": "path_locked"})
        return count


def _exec_move(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    from flowgate.infra.storage.safe_file_move import canonical_move_path, move_file
    from flowgate.infra.storage.safe_path import MutationPathUnsafeError
    import errno

    try:
        source = canonical_move_path(root, body["source_path"])
        target = canonical_move_path(root, body["target_path"])
        if os.path.normcase(source) == os.path.normcase(target):
            raise _OpError(422, details={"reason": "same_path"})
        with document_write_ports.write_paths([root / source, root / target]):
            size = move_file(root, source, target)
    except MutationPathUnsafeError as exc:
        raise _OpError(422, details={"reason": "unsafe_move_path"}) from exc
    except FileNotFoundError as exc:
        raise _OpError(404, details={"reason": "source_not_found"}) from exc
    except FileExistsError as exc:
        raise _OpError(409, details={"reason": "target_exists"}) from exc
    except PermissionError as exc:
        raise _OpError(403, details={"reason": "move_access_denied"}) from exc
    except OSError as exc:
        reason = "move_failed"
        status = 409
        if exc.errno in {errno.ENOTDIR, errno.ELOOP, errno.EXDEV, errno.EINVAL}:
            status, reason = 422, "invalid_move_path"
        elif exc.errno in {errno.ENOSYS, errno.ENOTSUP}:
            status, reason = 503, "atomic_move_unavailable"
        raise _OpError(status, details={"reason": reason}) from exc
    return {"source_path": source, "target_path": target, "moved": True, "size": size}, size


def _exec_remove(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    target = resolve_in_root(root, body["path"])
    if target is None:
        raise _OpError(422)
    # _validate_required guards HTTP input types, but the executing function itself also refuses
    # to promote the string "false" to true. A delete must be safe from tests and internal calls too.
    recursive = body.get("recursive", False) is True
    if target.is_dir():
        # Empty source directories need no recursive-delete privilege. rmdir is
        # atomic with respect to emptiness: a concurrent new file is never deleted.
        from flowgate.infra.storage.safe_path import resolve_mutation_target_no_alias, MutationPathUnsafeError
        normalized = path_exclusion_rules.normalize_repo_path(body["path"])
        if not normalized or ".git" in normalized.lower().split("/"):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        try:
            target = resolve_mutation_target_no_alias(root, body["path"], allow_missing_leaf=False)
        except MutationPathUnsafeError as exc:
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]}) from exc
        if not any(target.iterdir()):
            with document_write_ports.write_paths([], trees=[target]):
                try:
                    target.rmdir()
                except OSError as exc:
                    raise _OpError(409, details={"reason": "path_locked"}) from exc
            return ({"path": body["path"], "removed": True, "recursive": recursive,
                     "removed_file_count": 0}, None)
        # proposal 5-c (debris cleanup). With no way to delete a folder wholesale,
        # removing 261 files meant calling remove 261 times. Recursive delete is opened, but
        # **only for paths judged to be tool debris** — the same rule the screens and the
        # submission check use, so the mis-deletion risk narrows to one question: what counts as debris.
        if not recursive:
            raise _OpError(404)  # existing contract kept: a directory without recursive is a 404
        normalized = path_exclusion_rules.normalize_repo_path(body["path"])
        # An empty normalised result is the source root itself, and the root .git is recovery
        # data. Neither may ever be deleted recursively, whatever the debris rule says.
        if not normalized or normalized == ".git" or normalized.startswith(".git/"):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        if not path_exclusion_rules.is_excluded_path(normalized):
            raise _OpError(422, details={"reason": "not_tool_artifact", "path": body["path"]})
        removed = _delete_tree(target)
        return (
            {"path": body["path"], "removed": True, "recursive": True,
             "removed_file_count": removed},
            None,
        )
    if not target.is_file():
        raise _OpError(404)  # missing, or not a regular file (single-file removal, the plan)
    _delete_file(target)
    return ({"path": body["path"], "removed": True}, None)


def _is_excluded(real: str, base_real: str) -> bool:
    """True when `real` sits inside an excluded directory *below* `base_real`.

    the check is relative to the requested base, not to the source
    root, so pointing a scan AT `.venv` (path=".venv") still scans it — only
    incidental descent into one of these directories is skipped.
    """
    rel = os.path.relpath(real, base_real)
    if rel.startswith(".."):
        return False
    segments = rel.replace("\\", "/").split("/")[:-1]  # directory segments only
    return any(seg in _SCAN_EXCLUDE_DIRS for seg in segments)


def _iter_files(root: Path, base: Path, glob_filter: Optional[str]):
    """Yield (posix_relpath_from_root, abspath) for files under base, jailed to root."""
    root_real = os.path.realpath(str(root))
    base_real = os.path.realpath(str(base))
    candidates = base.glob(glob_filter) if glob_filter else base.rglob("*")
    for cand in candidates:
        real = os.path.realpath(str(cand))
        if not _under_root(real, root_real):
            continue  # symlink escape — skip
        if _is_excluded(real, base_real):
            continue  # dependency/VCS directory — not project source
        if not os.path.isfile(real):
            continue
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        yield rel, real


def _exec_grep(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    base = resolve_in_root(root, body.get("path") or "")
    if base is None:
        raise _OpError(422)
    if not base.is_dir():
        # pathlib's glob/rglob silently yield nothing for a file
        # or a nonexistent path, so a wrong `path` used to look identical to a
        # genuine zero-match search (both `ok:true, total:0`). Mirror _exec_read's
        # precedent (a bad target collapses to 404, whether missing or wrong type).
        raise _OpError(404)
    flags = re.IGNORECASE if body.get("ignore_case") else 0
    pattern = re.compile(body["pattern"], flags)
    max_results = body.get("max_results")
    glob_filter = body.get("glob")

    matches: list[dict] = []
    total = 0
    truncated = False
    # scanning used to continue after max_results was
    # reached so that `total` was an exact full count. That made a max_results=1
    # call walk the entire source root — the measured 40s freeze was exactly such
    # a call, and the cost grew linearly as the repo grew. Stop at the first file
    # that fills the quota instead.
    #
    # `total` therefore changes meaning: it is exact when truncated is False, and a
    # LOWER BOUND (matches counted before the scan stopped) when truncated is True.
    # A truncated response already told the caller the result set was incomplete, so
    # no caller could have been relying on an exact count in that branch.
    for rel, real in _iter_files(root, base, glob_filter):
        try:
            if os.path.getsize(real) > _GREP_FILE_SKIP_BYTES:
                continue
            with open(real, "rb") as fh:
                blob = fh.read()
            if b"\x00" in blob:
                continue  # binary — skip
            text = blob.decode("utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                total += 1
                if max_results is not None and len(matches) >= max_results:
                    truncated = True
                else:
                    matches.append({"file": rel, "line": lineno, "text": line})
        if truncated:
            # Finish the current file (its matches are already counted), then stop
            # walking the tree — the quota is full and every further file is pure cost.
            break
    return ({"matches": matches, "total": total, "truncated": truncated}, None)


def _exec_glob(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    base = resolve_in_root(root, body.get("path") or "")
    if base is None:
        raise _OpError(422)
    if not base.is_dir():
        # same silent-zero defect as _exec_grep, same fix.
        raise _OpError(404)
    root_real = os.path.realpath(str(root))
    base_real = os.path.realpath(str(base))
    paths: list[str] = []
    for cand in sorted(base.glob(body["pattern"])):
        real = os.path.realpath(str(cand))
        if not _under_root(real, root_real):
            continue
        if _is_excluded(real, base_real):
            continue  # dependency/VCS directory — not project source
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        paths.append(rel)
    return ({"paths": paths, "total": len(paths)}, None)


def _git_ref_output(root: Path, args: list[str]):
    from flowgate.delivery.gate.merge import review as git_service
    return git_service._run_git(args, cwd=root)


def _exec_ref_read(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["show", f"{body['ref']}:{body['path']}"])
    if proc.returncode != 0:
        raise _OpError(404)
    encoding = body.get("encoding") or "utf-8"
    raw = (proc.stdout or "").encode(encoding, errors="replace")
    start_line = body.get("start_line")
    if start_line is not None:
        # same line selector as the working-tree read, so a ref
        # read cannot reopen the start_line/end_line → whole-blob hole the review found.
        end_line = body["end_line"]
        if len(raw) > _MAX_READ_BYTES:
            raise _OpError(413)
        text = raw.decode(encoding, errors="replace")
        content, returned_start, returned_end, total_lines, eof = _slice_by_lines(text, start_line, end_line)
        returned_bytes = len(content.encode(encoding))
        return {
            "path": body["path"], "content": content, "encoding": encoding, "size": len(raw),
            "start_line": start_line, "end_line": end_line,
            "returned_start_line": returned_start, "returned_end_line": returned_end,
            "total_lines": total_lines, "returned_bytes": returned_bytes,
            "eof": eof, "truncated": not eof,
            "ref": body["ref"], "mode": "committed_tree",
        }, returned_bytes
    offset = body.get("offset") or 0
    limit = min(v for v in (body.get("length"), body.get("max_bytes"), len(raw) - offset) if v is not None)
    if limit > _MAX_READ_BYTES:
        raise _OpError(413)
    chunk = raw[offset:offset + max(limit, 0)]
    return {"path": body["path"], "content": chunk.decode(encoding, errors="replace"), "encoding": encoding, "size": len(raw), "offset": offset, "returned_bytes": len(chunk), "eof": offset + len(chunk) >= len(raw), "truncated": offset + len(chunk) < len(raw), "ref": body["ref"], "mode": "committed_tree"}, len(chunk)


def _exec_ref_grep(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    args = ["grep", "-n", "-E"] + (["-i"] if body.get("ignore_case") else []) + ["-e", body["pattern"], body["ref"], "--"]
    if body.get("path"):
        args.append(body["path"])
    proc = _git_ref_output(root, args)
    if proc.returncode not in (0, 1):
        raise _OpError(503)
    matches = []
    for row in (proc.stdout or "").splitlines():
        # With an explicit tree-ish git prefixes matches as ``<ref>:<path>``.
        # Remove only that known prefix before parsing the normal path:line:text form.
        prefix = f"{body['ref']}:"
        if row.startswith(prefix):
            row = row[len(prefix):]
        file, line, text = row.split(":", 2)
        matches.append({"file": file, "line": int(line), "text": text})
    if body.get("glob"):
        import fnmatch
        matches = [m for m in matches if fnmatch.fnmatch(m["file"], body["glob"])]
    limit = body.get("max_results")
    return {"matches": matches if limit is None else matches[:limit], "total": len(matches), "truncated": limit is not None and len(matches) > limit, "ref": body["ref"], "mode": "committed_tree"}, None


def _exec_ref_glob(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["ls-tree", "-r", "--name-only", body["ref"], "--"] + ([body["path"]] if body.get("path") else []))
    if proc.returncode != 0:
        raise _OpError(503)
    import fnmatch
    paths = [p for p in (proc.stdout or "").splitlines() if fnmatch.fnmatch(p, body["pattern"])]
    return {"paths": paths, "total": len(paths), "ref": body["ref"], "mode": "committed_tree"}, None


def _exec_ref_stat(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    proc = _git_ref_output(root, ["ls-tree", "-l", body["ref"], "--", body["path"]])
    if proc.returncode != 0:
        raise _OpError(503)
    row = (proc.stdout or "").strip()
    if not row:
        return {"path": body["path"], "exists": False, "type": None, "size": None, "mtime": None, "eol": None, "binary": None, "ref": body["ref"], "mode": "committed_tree"}, None
    meta, path = row.split("\t", 1)
    bits = meta.split()
    kind = "file" if bits[1] == "blob" else "dir" if bits[1] == "tree" else "other"
    return {"path": path, "exists": True, "type": kind, "size": int(bits[3]) if kind == "file" and bits[3] != "-" else None, "mtime": None, "eol": None, "binary": None, "ref": body["ref"], "mode": "committed_tree"}, None


# ── Envelope / logging / continuation ─────────────────────────────────────────

def _envelope(
    ok: bool,
    op: str,
    *,
    extra: Optional[dict] = None,
    error: Optional[dict] = None,
    continuation: Optional[dict] = None,
) -> dict:
    """common response envelope."""
    env: dict = {"ok": ok, "op": op, "server_ts": now_iso()}
    if error is not None:
        env["error"] = error
    if continuation is not None:
        env["continuation"] = continuation
    if extra:
        env.update(extra)
    return env


# Generic per-status envelope text, one set per worker display locale
# (the earlier implementation: this dict used to carry only Korean text regardless of the worker's
# requested locale — the 7 status codes below were always rendered in Korean even
# when the calling worker's continuation_locale was ja/en).
_ERROR_MESSAGES = {
    "ko": {
        401: "토큰이 없거나 유효하지 않습니다.",
        403: "해당 작업을 수행할 권한이 없습니다.",
        404: "대상 경로를 찾을 수 없습니다.",
        409: "대상 파일이 이미 존재합니다 (mode=create).",
        413: "요청 또는 대상 크기가 허용치를 초과했습니다.",
        422: "요청 형식이 올바르지 않습니다.",
        503: "서버가 일시적으로 요청을 처리할 수 없습니다.",
    },
    "en": {
        401: "The token is missing or invalid.",
        403: "You do not have permission to perform this operation.",
        404: "The target path could not be found.",
        409: "The target file already exists (mode=create).",
        413: "The request or target size exceeds the allowed limit.",
        422: "The request format is invalid.",
        503: "The server is temporarily unable to process the request.",
    },
    "ja": {
        401: "トークンが存在しないか無効です。",
        403: "この操作を行う権限がありません。",
        404: "対象のパスが見つかりません。",
        409: "対象のファイルは既に存在します (mode=create)。",
        413: "リクエストまたは対象のサイズが許容範囲を超えています。",
        422: "リクエストの形式が正しくありません。",
        503: "サーバーが一時的にリクエストを処理できません。",
    },
}


_CUSTOM_ERROR_MESSAGES = {
    # : permission/lock failures went out as a 503 "the server cannot handle the
    # request temporarily". The AI believed "temporarily", knocked three more times, and it was
    # never going to work. What a retry can fix and what it cannot must give different answers.
    "path_locked": {
        "ko": "읽기 전용이거나 다른 프로세스가 잡고 있어 지울 수 없습니다. 재시도해도 같은 결과입니다 — 잠금을 푼 뒤 다시 요청하세요.",
        "en": "The path is read-only or held by another process and cannot be deleted. Retrying will not help — release the lock first.",
        "ja": "読み取り専用か他のプロセスが掴んでいるため削除できません。再試行しても同じ結果です — ロックを解除してから再度要求してください。",
    },
    "not_tool_artifact": {
        "ko": "재귀 삭제는 도구가 남긴 흔적에만 허용됩니다. '{path}' 는 작업 산출물로 판정되므로 파일 단위로 지우세요.",
        "en": "Recursive delete is allowed only for tool-generated artifacts. '{path}' is judged real work — delete it file by file.",
        "ja": "再帰削除はツールが残した痕跡にのみ許可されます。'{path}' は作業成果物と判定されるため、ファイル単位で削除してください。",
    },
    # v02gui 0015 T5 -- write/patch content guards.
    "base_changed": {
        "ko": "읽은 뒤 파일이 바뀌었습니다(base_sha256 불일치). 다시 read해서 최신 내용 기준으로 수정하세요.",
        "en": "The file changed after you read it (base_sha256 mismatch). Read it again and edit from the current content.",
        "ja": "読み取り後にファイルが変更されました(base_sha256 不一致)。再度 read して最新の内容から編集してください。",
    },
    "masked_substitution_suspect": {
        "ko": "원문 값이 '***'로 바뀐 줄이 있어 거부했습니다(줄 {lines}). 마스킹된 read 결과를 되쓴 것일 수 있습니다. 원문을 바꾸지 않는 patch로 고치고, 정말 의도한 치환이면 allow_mask_substitution=true와 reason을 보내세요.",
        "en": "Refused: line(s) {lines} replace original text with '***', which looks like a masked read written back. Edit with a patch that leaves the original intact; if the substitution is intended, send allow_mask_substitution=true with a reason.",
        "ja": "原文の値が '***' に置き換わった行があるため拒否しました(行 {lines})。マスクされた read 結果を書き戻した可能性があります。原文を変えない patch で直し、本当に意図した置換なら allow_mask_substitution=true と reason を送ってください。",
    },
    "replacement_char_introduced": {
        "ko": "디스크에 없던 U+FFFD(대체 문자)가 새로 들어간 줄이 있어 거부했습니다(줄 {lines}). 디코딩이 바꾼 read 결과를 되쓰면 원래 바이트가 사라집니다. 의도한 문자라면 allow_replacement_char=true와 reason을 보내세요.",
        "en": "Refused: line(s) {lines} add U+FFFD replacement characters that are not on disk. Writing back a read whose decoding replaced bytes destroys the original bytes. If intended, send allow_replacement_char=true with a reason.",
        "ja": "ディスクになかった U+FFFD(置換文字)が新たに入った行があるため拒否しました(行 {lines})。デコードで置換された read 結果を書き戻すと元のバイトが失われます。意図した文字なら allow_replacement_char=true と reason を送ってください。",
    },
    "override_reason_required": {
        "ko": "allow_mask_substitution 또는 allow_replacement_char를 쓰려면 비어 있지 않은 reason이 필요합니다.",
        "en": "allow_mask_substitution or allow_replacement_char requires a non-empty reason.",
        "ja": "allow_mask_substitution または allow_replacement_char を使うには空でない reason が必要です。",
    },
    "no_op_edit": {
        "ko": "old_string과 new_string이 동일합니다.",
        "en": "old_string and new_string must be different.",
        "ja": "old_string と new_string は異なる値にしてください。",
    },
    "no_match": {
        "ko": "old_string과 일치하는 내용을 찾지 못했습니다 (0건).",
        "en": "No content matching old_string was found (0 matches).",
        "ja": "old_string に一致する内容が見つかりませんでした (0件)。",
    },
    "multiple_matches": {
        "ko": "old_string이 {match_count}곳에서 일치합니다. 앞뒤 문맥을 포함해 유일하게 만들거나 replace_all=true를 지정하세요.",
        "en": "old_string matches {match_count} locations. Include surrounding context to make it unique, or set replace_all=true.",
        "ja": "old_string は {match_count} 箇所に一致します。前後の文脈を含めて一意にするか、replace_all=true を指定してください。",
    },
}

_CONTINUATION_MESSAGES = {
    "ko": {
        "with_report": "작업을 완료했습니다. 변경 내용을 레포트({report_doc_id})에 이어 정리해 제출을 계속해 주세요.",
        "without_report": "작업을 완료했습니다. 변경 내용을 작업 레포트(TR)로 정리해 제출을 이어가 주세요.",
    },
    "en": {
        "with_report": "The operation is complete. Continue by documenting and submitting the changes in report {report_doc_id}.",
        "without_report": "The operation is complete. Continue by documenting and submitting the changes in a task report (TR).",
    },
    "ja": {
        "with_report": "作業が完了しました。変更内容をレポート({report_doc_id})にまとめ、提出を続けてください。",
        "without_report": "作業が完了しました。変更内容を作業レポート(TR)にまとめ、提出を続けてください。",
    },
}


def _locale_for_grant(grant: Optional[dict]) -> str:
    """Worker display locale for a resolved grant, or the ko fallback.

    Mirrors mention_service's continuation_locale convention: a worker grant is
    backed by an inbox token carrying `continuation_locale` (set from the
    unmanned chain's chosen locale, the regression), so the error envelope
    should match the same language the worker's mentions are already in. A
    grant with no backing token (legacy / non-worker grant, or auth failure
    where `grant` is None) has no locale signal, so it falls back to ko —
    unchanged prior behavior.
    """
    if grant is None:
        return template_provision.FALLBACK_LOCALE
    token_rec = _worker_token_for_grant(grant)
    if not token_rec:
        return template_provision.FALLBACK_LOCALE
    return template_provision.normalize_locale(token_rec.get("continuation_locale"))


def _fail_envelope(op: str, status: int, locale: str = "ko") -> dict:
    code = ERROR_CODE_BY_STATUS[status]
    messages = _ERROR_MESSAGES.get(locale) or _ERROR_MESSAGES[template_provision.FALLBACK_LOCALE]
    return _envelope(
        False,
        op,
        error={"code": code, "message": messages.get(status, code)},
    )


def _op_error_message(exc: _OpError, locale: str) -> str:
    from flowgate.flow.graph.http.graph_messages import SOURCE_MESSAGES
    source_code = (exc.details or {}).get("code")
    if source_code in SOURCE_MESSAGES:
        return SOURCE_MESSAGES[source_code].get(locale) or SOURCE_MESSAGES[source_code]["ko"]
    code = ERROR_CODE_BY_STATUS[exc.status]
    messages = _ERROR_MESSAGES.get(locale) or _ERROR_MESSAGES[template_provision.FALLBACK_LOCALE]
    reason = (exc.details or {}).get("reason")
    custom = _CUSTOM_ERROR_MESSAGES.get(reason, {}).get(locale)
    if custom:
        return custom.format(**(exc.details or {}))
    if exc.message and (locale == "ko" or not re.search(r"[가-힣]", exc.message)):
        return exc.message
    return messages.get(exc.status, code)


def _log_targets(op: str, body: dict) -> tuple[Optional[str], Optional[str]]:
    """(target_path, target_pattern) for op_log (DB0007 §6)."""
    path = body.get("path") if isinstance(body.get("path"), str) else None
    if op == "move":
        return tuple(body.get(key) if isinstance(body.get(key), str) else None
                     for key in ("source_path", "target_path"))
    if op == "grep":
        pattern = body.get("glob") if isinstance(body.get("glob"), str) else None
    elif op == "glob":
        pattern = body.get("pattern") if isinstance(body.get("pattern"), str) else None
    else:
        pattern = None
    return path, pattern


def _log(
    grant: dict,
    op: str,
    target_path: Optional[str],
    target_pattern: Optional[str],
    *,
    status: int,
    bytes_processed: Optional[int] = None,
) -> None:
    """⑥ — record one op_log row (every attempt after authentication passes). Never raises."""
    if status == 200:
        result, error_code = "success", None
    else:
        result = RESULT_BY_STATUS[status]
        error_code = ERROR_CODE_BY_STATUS[status]
    try:
        db_oplog.insert(
            grant_id=grant["grant_id"],
            op=op,
            result=result,
            error_code=error_code,
            target_path=target_path,
            target_pattern=target_pattern,
            bytes_processed=bytes_processed,
        )
    except Exception:
        # A history-write failure must not block the user response (best-effort, the earlier implementation).
        pass


def _continuation(grant: dict, locale: str = "ko") -> dict:
    """⑦ — locale-safe completion ment for mutation success."""
    report_doc_id = grant.get("report_doc_id")
    copy = _CONTINUATION_MESSAGES.get(locale) or _CONTINUATION_MESSAGES["ko"]
    key = "with_report" if report_doc_id else "without_report"
    ment = copy[key].format(report_doc_id=report_doc_id)
    return {"ment": ment, "report_doc_id": report_doc_id, "next_action": "write_report"}


# ── Pipeline entry ─────────────────────────────────────────────────────────────

def handle(operation: str, raw_token: Optional[str], body: Optional[dict]) -> tuple[int, dict]:
    """Run the full pipeline. Returns (http_status, response_envelope).

    Fail-fast order: 401 ▶ 403 ▶ 422 ▶ 404 ▶ 409 ▶ 413 ▶ 503.
    """
    op = operation
    body = body if isinstance(body, dict) else {}

    grant = _authenticate(raw_token)
    if grant is None:
        return 401, _fail_envelope(op, 401)

    locale = _locale_for_grant(grant)
    if op not in OP_SCOPE:
        return 422, _fail_envelope(op, 422, locale)

    log_path, log_pattern = _log_targets(op, body)
    try:
        # A document-only attempt always reports the source boundary, even for
        # document kinds without CRUD scopes. This grants no additional scope.
        attempt_root = _attempt_source_root(grant, op)
        if OP_SCOPE[op] not in db_grants.get_scopes(grant["grant_id"]):
            raise _OpError(403)
        _validate_paths(op, body)
        _validate_allowed_fields(op, body)
        _validate_required(op, body)

        if attempt_root is not None:
            root = attempt_root
        elif op in _MUTATING_OPS:
            # Always run the existing resolver first. It owns the long-standing
            # branch-merge claim, worktree self-heal and non-Git base fallback contracts.
            root = _resolve_root_for_mutation(grant, op)
        else:
            root = _resolve_src_root(grant, op)
        if root is None:
            raise _OpError(503)
        if op in {"diff", "log", "merge_preview"} and "target_ref" not in body:
            body = {**body, "target_ref": _default_target_ref(grant, root)}

        attempt_token = _worker_token_for_grant(grant)
        attempt_bound = graph_source_hooks.binding(attempt_token)
        guarded_group_mutation = (
            op in {"write", "patch", "remove", "move"} and bool(grant.get("group_id"))
        )
        if op in {"write", "patch", "remove", "move"} and attempt_bound:
            with graph_source_hooks.mutation(attempt_token) as attempt_root:
                extra, nbytes = _execute_recorded(op, body, attempt_root, grant, attempt_token)
        elif guarded_group_mutation:
            # TR2 ownership exists only for Git-managed group worktrees. A non-integrated
            # project with a group_id intentionally keeps the pre-0641 base fallback path.
            from flowgate.delivery.gate.repository import git_integration as db_git
            cfg = db_git.get_config(grant["project"])
            git_group_worktree = bool(cfg and cfg.get("enabled"))

            if git_group_worktree:
                from flowgate.delivery.report.tr2 import file_policy as tr2_policy
                recursive = op == "remove" and body.get("recursive", False) is True
                try:
                    with tr2_policy.general_source_mutation(
                        grant["project"],
                        grant["group_id"],
                        exact_paths=(
                            [body["source_path"], body["target_path"]] if op == "move"
                            else [] if recursive else [body["path"]]
                        ),
                        recursive_paths=[body["path"]] if recursive else [],
                        allow_missing_leaf=True,
                    ) as mutation:
                        # Re-run the legacy mutation resolver while holding the Group
                        # lock and require it to identify the same live worktree.
                        locked_root = _resolve_root_for_mutation(grant, op)
                        if Path(locked_root).resolve() != mutation.root:
                            raise _OpError(
                                409,
                                details={
                                    "reason": "worktree_changed",
                                    "group_id": grant["group_id"],
                                },
                            )
                        extra, nbytes = _execute_recorded(op, body, mutation.root, grant, attempt_token)
                except tr2_policy.Tr2FilePolicyError as exc:
                    status = 409 if exc.code in {
                        tr2_policy.TR2_MANAGED_FILE,
                        tr2_policy.SOURCE_MUTATION_BUSY,
                        tr2_policy.SOURCE_WORKTREE_UNAVAILABLE,
                    } else 422
                    raise _OpError(
                        status,
                        details=exc.details,
                        message=(
                            "TR2-managed source paths can only be changed through TR2"
                            if exc.code == tr2_policy.TR2_MANAGED_FILE
                            else "source mutation path is not allowed"
                        ),
                    ) from exc
            else:
                # Important compatibility branch: group_id alone never opts a non-Git
                # project into TR2 ownership semantics.
                extra, nbytes = _execute_recorded(op, body, root, grant, attempt_token)
        else:
            extra, nbytes = _execute_recorded(op, body, root, grant, attempt_token)
    except graph_source_hooks.GraphSourceError as exc:
        _log(grant, op, log_path, log_pattern, status=409)
        return 409, _envelope(False, op, error={"code": exc.code, "message": exc.message, "details": exc.details})
    except _OpError as exc:
        _log(grant, op, log_path, log_pattern, status=exc.status)
        if exc.details is not None or exc.message is not None:
            policy_code = (exc.details or {}).get("code")
            if policy_code in {"TR2_MANAGED_FILE", "SOURCE_PATH_ALIAS_NOT_ALLOWED",
                               "graph_git_required", "graph_worktree_unavailable",
                               "graph_attempt_source_unsupported"}:
                code = policy_code
            else:
                code = ERROR_CODE_BY_STATUS[exc.status]
            error = {
                "code": code,
                "message": _op_error_message(exc, locale),
            }
            if exc.details is not None:
                error["details"] = exc.details
            return exc.status, _envelope(False, op, error=error)
        return exc.status, _fail_envelope(op, exc.status, locale)
    except HTTPException as exc:
        if exc.status_code == 409 and exc.detail == "card_document_edit_required":
            _log(grant, op, log_path, log_pattern, status=409)
            return 409, _envelope(False, op, error={
                "code": "card_document_edit_required",
                "message": "Use the card document revision endpoint to edit this body.",
            })
        status = exc.status_code if exc.status_code in ERROR_CODE_BY_STATUS else 503
        _log(grant, op, log_path, log_pattern, status=status)
        return status, _fail_envelope(op, status, locale)
    except OSError:
        _log(grant, op, log_path, log_pattern, status=503)
        return 503, _fail_envelope(op, 503, locale)
    except Exception:
        _log(grant, op, log_path, log_pattern, status=503)
        return 503, _fail_envelope(op, 503, locale)

    _log(grant, op, log_path, log_pattern, status=200, bytes_processed=nbytes)
    if op in _MUTATING_OPS:
        _emit_explorer_refresh(grant, op)
    continuation = _continuation(grant, locale) if op in _MUTATING_OPS else None
    return 200, _envelope(True, op, extra=extra, continuation=continuation)

def _emit_explorer_refresh(grant: dict, op: str) -> None:
    """Best-effort file_explorer_refresh broadcast after a worker source mutation
    (2-d). Scoped to the worker's project (and group when known) so
    the operator's explorer re-fetches the tree / change list / dirty markers."""
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.FILE_EXPLORER_REFRESH,
            payload={"operation": op, "source": "remote_worker"},
            audience="*",
            project=grant.get("project"),
            group_id=grant.get("group_id"),
            doc_id=None,
        ))
    except Exception:
        pass
