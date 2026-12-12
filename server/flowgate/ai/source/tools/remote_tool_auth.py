"""Remote tool step 1: authentication, worker grants and worker-token scopes.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.ai.source.repository import remote_tool_grants as db_grants
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.account.identity.tokens import service as token_service
# the Designer card port of the step type judgement (stdlib only).
from flowgate.ai.invoke import worker_step_type_hooks
from flowgate.ai.source.tools.remote_tool_common import (
    _SELF_SCOPED_WORK_TYPES,
    _WORKER_GRANT_PREFIX,
    graph_source_hooks,
)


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
