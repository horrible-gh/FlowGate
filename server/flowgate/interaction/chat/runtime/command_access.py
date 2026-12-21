"""Chat command requests: the command error, the run token's live check and the command worktree.

Split out of ``command``; ``command`` re-exports every name defined here.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.delivery.gate.merge import review as git_service


class ChatCommandError(Exception):
    def __init__(self, status: int, code: str, message: Optional[str] = None):
        self.status, self.code, self.message = status, code, message or code
        super().__init__(self.message)


def _live_token_id(run: dict) -> str:
    """The run's current token id: ``current_token_id`` first, else the admission ``token_id``."""
    return str(run.get("current_token_id") or run.get("token_id") or "")


def _forbidden(message: str) -> ChatCommandError:
    return ChatCommandError(403, "chat_command_forbidden", message)


def _require_read_write(run: dict, token_id: Optional[str]) -> None:
    """Fixed issued-token capability (0180): only a live ``read_write`` CH token may run commands.

    The authority is the persisted row of the run's current token -- never the run's own
    ``source_access`` nor the user's current settings. ``token_id`` (the request's token) must
    be that same live token, so a request can not outlive a replaced/revoked token. Anything
    missing, null, legacy or corrupt fails closed, using the registry's own kind judgment.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    live_id = _live_token_id(run)
    if not live_id or str(token_id or "") != live_id:
        raise _forbidden("AI token is not current for this run")
    rec = db_tokens.get_by_id(live_id)
    if not rec or rec.get("action_scope") != "chat":
        raise _forbidden("a live AI chat run token is required")
    axes = (
        (rec.get("project"), run.get("project_id")), (rec.get("group_id"), run.get("group_id")),
        (rec.get("ai_run_id"), run.get("run_id")), (rec.get("doc_ref"), run.get("doc_ref")),
    )
    if any(not left or str(left) != str(right or "") for left, right in axes):
        raise _forbidden("AI run/token scope does not match")
    try:
        expires = datetime.fromisoformat(str(rec.get("expires_at")))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        expired = expires < datetime.now(timezone.utc)
    except ValueError:
        expired = True
    if rec.get("revoked_at") or rec.get("consumed_at") or expired:
        raise _forbidden("AI token is no longer live")
    if tool_registry.kind_for_token(rec)[0] != "read_write":
        raise ChatCommandError(403, "chat_command_capability_required",
                               "this AI chat run was issued without source write access")


def worktree_root(project_id: str, group_id: str, expected: Optional[str] = None,
                  *, token_id: Optional[str] = None) -> Path:
    """The group's managed worktree, strictly -- never the base checkout.

    ``expected`` is the root the run was admitted with; a mismatch (the group was
    re-provisioned, the run fell back to another checkout) refuses instead of running
    the command somewhere the conversation is not working.
    """
    from flowgate.flow.graph.ports import graph_source_hooks
    token = db_tokens.get_by_id(token_id) if token_id else None
    if token_id and not token:
        raise ChatCommandError(409, "chat_command_worktree_unavailable", "source token is missing")
    try:
        root = graph_source_hooks.source_root(token, project_id=project_id, group_id=group_id)
    except graph_source_hooks.GraphSourceError as exc:
        raise ChatCommandError(409, exc.code, exc.message) from exc
    try:
        root, reason = (root, "worktree") if root is not None else git_service.effective_src_root_ex(project_id, group_id)
    except Exception as exc:
        raise ChatCommandError(409, "chat_command_worktree_unavailable", str(exc)[:200]) from exc
    if reason != "worktree" or not root:
        raise ChatCommandError(409, "chat_command_worktree_unavailable",
                               "this group has no managed worktree to run commands in")
    try:
        path = Path(root).resolve(strict=True)
    except OSError as exc:
        raise ChatCommandError(409, "chat_command_worktree_unavailable", str(exc)[:200]) from exc
    if expected:
        try:
            bound = Path(expected).resolve(strict=False)
        except OSError:
            bound = Path(expected)
        if bound != path:
            raise ChatCommandError(409, "chat_command_worktree_mismatch",
                                   "the run's source root is not this group's worktree")
    return path
