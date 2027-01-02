"""Chat command requests: run budget and progress, token access checks and the command worktree.

Split out of ``commands``; ``commands`` re-exports every name defined here.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from flowgate.interaction.chat.session import command_policy as policy
from flowgate.interaction.chat.session import contracts as c
from flowgate.interaction.chat.session import backends
from flowgate.shared import locale as request_locale
from flowgate.workspace.conversation.repository import conversation_turns

logger = logging.getLogger("flowgate.interaction.chat.session.commands")


def chat_run_budget_sec(run: Optional[dict]) -> float:
    """Seconds a command of ``run`` may still wait or run: hard-ceiling remainder minus safety.

    ``= _absolute_remaining_sec(run) - RUN_SAFETY_SEC``. Recomputed at every
    check by its callers. A run whose clock cannot be read has no budget.
    """
    if not run:
        return 0.0
    try:
        return backends.absolute_remaining_sec(run) - c.RUN_SAFETY_SEC
    except Exception:
        logger.warning("chat run budget unreadable for %s", (run or {}).get("run_id"), exc_info=True)
        return 0.0


def note_progress(run: Optional[dict]) -> None:
    """Record command activity as progress of ``run``. Never raises."""
    if not run:
        return
    try:
        now = backends.now_mono()
        run["stall_anchor_mono"] = now
        run["last_progress_mono"] = now
        run["last_progress_at"] = _now_iso()
        run["last_progress_signal"] = "command"
        run["progress_observations"] = int(run.get("progress_observations") or 0) + 1
    except Exception:
        logger.debug("chat command progress note failed", exc_info=True)


def _now_iso() -> str:
    from flowgate.infra.db.connection import now_iso

    return now_iso()


def _live_run(run_id: Optional[str]) -> Optional[dict]:
    return backends.get_run_record(run_id)


def command_locale(run: Optional[dict]) -> str:
    """The language of ``run``'s chat, for what the server adds to a command's output: the newest person turn of
    its conversation, else ko. The executing thread has no request. Never raises."""
    doc_id = (run or {}).get("doc_ref")
    try:
        language = conversation_turns.latest_user_locale(doc_id) if doc_id else None
    except Exception:  # noqa: BLE001 -- the command goes on in ko
        logger.debug("chat command language unreadable for %s", doc_id, exc_info=True)
        language = None
    return request_locale.normalize(language)


def _provider_name(run: dict) -> Optional[str]:
    provider = run.get("provider")
    if isinstance(provider, dict):
        provider = provider.get("name") or provider.get("id")
    return str(provider)[:200] if provider else None


def _run_token_id(run: Optional[dict]) -> str:
    """The run's current token id: ``current_token_id`` first, else the admission ``token_id``."""
    return str((run or {}).get("current_token_id") or (run or {}).get("token_id") or "")


def _token_expired(rec: dict) -> bool:
    try:
        expires = datetime.fromisoformat(str(rec.get("expires_at")))
    except (TypeError, ValueError):
        return True             # unreadable expiry fails closed
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires <= datetime.now(timezone.utc)


def stored_execute_scope(token_id: Optional[str]) -> bool:
    """Whether the command of this request token is resolved under the execute-mode rules right before it starts.

    Never refuses and never raises: why a token may not run the command any more (revoked, cancelled, narrowed) is
    told by the live check that follows, so only an edit token answers False -- anything unreadable is refused there."""
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.ai.source.tools import registry as tool_registry

    try:
        access = tool_registry.command_access_for_token(db_tokens.get_by_id(token_id) if token_id else None)
    except Exception:
        logger.warning("chat command token access unreadable for %s", token_id, exc_info=True)
        access = None
    return access != tool_registry.COMMAND_ACCESS_EDIT


def _require_execute_scope(command: object) -> None:
    """Execute mode: refuse a command its rules refuse (``policy.execute_mode_refusal``).

    ``command`` is a validated :class:`policy.ChatCommand`, or a stored request row, which is
    validated and classified again here -- the stored category is never trusted.
    """
    if isinstance(command, dict):
        try:
            command = policy.validate_request({
                "program": command.get("program"),
                "args": list(command.get("args") or []),
                "cwd": command.get("cwd_relative") or ".",
                "timeout_seconds": int(command.get("timeout_seconds") or policy.TIMEOUT_DEFAULT_SEC),
            }, execute=True)
        except Exception as exc:
            raise c.ConversationError(403, c.ERR_EXECUTE_MODE_DENIED,
                                      "the stored command could not be judged for execute mode") from exc
    try:
        reason = policy.execute_mode_refusal(command)
    except Exception:
        logger.warning("execute mode judgement failed", exc_info=True)
        reason = "the command could not be judged for execute mode"
    if reason:
        raise c.ConversationError(403, c.ERR_EXECUTE_MODE_DENIED, reason)


def _require_command_access(run: dict, token_id: Optional[str], command: object = None) -> str:
    """Fixed issued-token capability: only a live CH token issued with command access runs commands.

    Returns ``"edit"`` (a ``read_write`` token: edit, or an edit_once that won its claim --
    the 0180 rule) or ``"execute"`` (an execute-mode token: commands only, its source stays
    ``read``; the earlier change). A reading-mode token is refused. With ``command``
    given, an execute token is also held to :func:`_require_execute_scope`.

    The authority is the persisted row of the run's current token -- never the run's own
    flags nor the user's current source-access setting, so an ``edit_once`` token that won
    its claim stays ``read_write`` for its whole run even after the setting fell back to
    ``read_only``, and a reading token is never lifted by a later switch to execute or edit.
    ``token_id`` is the token the request belongs to: at creation the caller's, at approval
    and spawn the one stored on the request row. It must still be the run's current token,
    so a request never outlives a replaced, revoked, expired or consumed token. Anything
    missing, legacy or corrupt fails closed through the registry's own judgement
    (``tool_registry.command_access_for_token``).
    """
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.ai.source.tools import registry as tool_registry

    live_id = _run_token_id(run)
    if not live_id or str(token_id or "") != live_id:
        raise c.ConversationError(403, c.ERR_FORBIDDEN, "AI token is not current for this run")
    try:
        rec = db_tokens.get_by_id(live_id)
    except Exception as exc:
        logger.warning("chat command token read failed for %s", run.get("run_id"), exc_info=True)
        raise c.ConversationError(403, c.ERR_FORBIDDEN, "AI token could not be verified") from exc
    if not rec or rec.get("action_scope") != "chat":
        raise c.ConversationError(403, c.ERR_FORBIDDEN, "a live AI chat run token is required")
    axes = (
        (rec.get("project") or rec.get("project_id"), run.get("project_id")),
        (rec.get("group_id"), run.get("group_id")),
        (rec.get("ai_run_id"), run.get("run_id")),
        (rec.get("doc_ref"), run.get("doc_ref")),
    )
    if any(not left or str(left) != str(right or "") for left, right in axes):
        raise c.ConversationError(403, c.ERR_FORBIDDEN, "AI run/token scope does not match")
    if rec.get("revoked_at") or rec.get("consumed_at") or _token_expired(rec):
        raise c.ConversationError(403, c.ERR_FORBIDDEN, "AI token is no longer live")
    try:
        access = tool_registry.command_access_for_token(rec)
    except Exception:
        logger.warning("chat command token access unreadable for %s", run.get("run_id"), exc_info=True)
        access = None
    if access not in (tool_registry.COMMAND_ACCESS_EDIT, tool_registry.COMMAND_ACCESS_EXECUTE):
        raise c.ConversationError(403, c.ERR_CAPABILITY_REQUIRED,
                                  "this AI chat run was issued in reading mode, without command access")
    if access == tool_registry.COMMAND_ACCESS_EXECUTE and command is not None:
        _require_execute_scope(command)
    return access


def worktree_root(project_id: str, group_id: str, expected: Optional[str] = None,
                  *, token_id: Optional[str] = None) -> Path:
    """The group's managed worktree, strictly -- never the base checkout.

    ``expected`` is the root the run was admitted with; a mismatch (re-provisioned group,
    a run that fell back to another checkout) refuses instead of running elsewhere.
    """
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.flow.graph.ports import graph_source_hooks
    token = db_tokens.get_by_id(token_id) if token_id else None
    if token_id and not token:
        raise c.ConversationError(409, c.ERR_WORKTREE_UNAVAILABLE, "source token is missing")
    try:
        root = graph_source_hooks.source_root(token, project_id=project_id, group_id=group_id)
    except graph_source_hooks.GraphSourceError as exc:
        raise c.ConversationError(409, exc.code, exc.message) from exc
    try:
        root, reason = ((root, backends.WORKTREE_REASON) if root is not None
                        else backends.effective_src_root_ex(project_id, group_id))
    except Exception as exc:
        raise c.ConversationError(409, c.ERR_WORKTREE_UNAVAILABLE, str(exc)[:200]) from exc
    if reason != backends.WORKTREE_REASON or not root:
        raise c.ConversationError(409, c.ERR_WORKTREE_UNAVAILABLE,
                                  "this group has no managed worktree to run commands in")
    try:
        path = Path(root).resolve(strict=True)
    except OSError as exc:
        raise c.ConversationError(409, c.ERR_WORKTREE_UNAVAILABLE, str(exc)[:200]) from exc
    if expected:
        try:
            bound = Path(expected).resolve(strict=False)
        except OSError:
            bound = Path(expected)
        if bound != path:
            raise c.ConversationError(409, c.ERR_WORKTREE_MISMATCH,
                                      "the run's source root is not this group's worktree")
    return path


def resolve_policy(user_id: Optional[str]) -> str:
    """Read per request, so a policy switched mid-run applies to the next command."""
    try:
        value = backends.resolve_command_policy(user_id)
    except Exception:
        logger.warning("chat command policy unavailable; using default", exc_info=True)
        return c.POLICY_USER_APPROVAL
    return value if value in c.COMMAND_POLICIES else c.POLICY_USER_APPROVAL
