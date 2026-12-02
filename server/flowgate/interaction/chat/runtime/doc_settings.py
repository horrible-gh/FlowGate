"""Per-chat settings of one user: the chat's AI and its context checkpoint.

* **The chat's AI.**  Each chat keeps the AI its user picked, so switching chats no longer carries
  one chat's pick into another. The screen sends the pick with every AI call (``provider_id`` of
  ``/ai-invoke/start``), so what the picker shows is what runs. A stored pick that is no longer
  selectable is not an error on read: the screen falls back to the user's default AI.
* **The context checkpoint.**  A message seq plus a kind: ``include`` (send from this message) or
  ``exclude`` (send from the next message). It applies only while the user's context mode is
  [checkpoint] or [checkpoint_recent]. Without a checkpoint, [checkpoint] sends the last 5 turns
  and [checkpoint_recent] sends the configured last X turns. With a checkpoint, [checkpoint_recent]
  also caps the window at X turns. [recent] / [all] ignore it (the stored checkpoint is kept).
  Both context paths (the API model window in ``ai_invoke.worker`` and the CLI/Agent mention in
  ``invoke_mention_service``) get their window from :func:`context_window`, so the two can never
  disagree. Earlier turns stay readable through the backward link. The AI is told only the range it
  received, never the checkpoint itself.

Like the user-level chat settings, a broken row must never stop a chat: the context readers never
raise, and a bad value arriving in a PATCH is a 422 naming its field.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from flowgate.workspace.conversation.repository import conversation_turns
from flowgate.workspace.conversation.repository import user_conversation_settings as store
from flowgate.interaction.chat.runtime import settings as chat_settings_service

_log = logging.getLogger(__name__)

PATCH_FIELDS = ("provider_id", "context_checkpoint_seq", "context_checkpoint_kind", "timeout_minutes",
                "timeout_seconds", "command_timeout_seconds", "card_followup_limit")
# F95 카드 후속 처리: NULL reads as 3 wake-ups, 0 is 안 함 (the card run's stop never calls the chat again).
CARD_FOLLOWUP_DEFAULT = 3
CARD_FOLLOWUP_MAX = 10
CHECKPOINT_KINDS = store.CHECKPOINT_KINDS
CHECKPOINT_KIND_DEFAULT = store.CHECKPOINT_KIND_DEFAULT


class ChatDocSettingsError(ValueError):
    """A PATCH field the server refuses (422). ``field`` names the box that is wrong."""

    def __init__(self, field: str, message: str, reason: str = "invalid"):
        super().__init__(message)
        self.field = field
        self.message = message
        self.reason = reason


def _view(row: Optional[dict]) -> dict:
    row = row or {}
    return {
        "provider_id": row.get("provider_id"),
        "timeout_minutes": row.get("timeout_minutes"),
        "timeout_seconds": row.get("timeout_seconds"),
        "command_timeout_seconds": row.get("command_timeout_seconds"),
        "card_followup_limit": row.get("card_followup_limit"),
        "context_checkpoint_seq": row.get("context_checkpoint_seq"),
        "context_checkpoint_kind": row.get("context_checkpoint_kind", "timeout_minutes"),
        "updated_at": row.get("updated_at"),
    }


def get_settings(user_id: str, doc_id: str) -> dict:
    """The user's settings of this chat; an unsaved chat answers nulls."""
    return _view(store.get(user_id, doc_id))


def _validate_provider(value: Any, project_id: Optional[str], user_id: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ChatDocSettingsError("provider_id", "provider_id must be a string or null.")
    value = value.strip()
    if not value:
        return None
    from flowgate.account.settings.ai import service as ai_settings_service

    try:
        selectable = ai_settings_service.selectable_provider(project_id, value, user_id)
    except LookupError:
        selectable = None
    if selectable is None:
        raise ChatDocSettingsError(
            "provider_id", "provider_id is not an AI you can select in this project.", "provider_unavailable",
        )
    return value


def _validate_checkpoint(value: Any, doc_id: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ChatDocSettingsError("context_checkpoint_seq", "context_checkpoint_seq must be an integer or null.")
    head = conversation_turns.current_head_seq(doc_id)
    if value < 1 or value > head:
        raise ChatDocSettingsError(
            "context_checkpoint_seq",
            f"context_checkpoint_seq must be between 1 and {head}.",
            "out_of_range",
        )
    return value


def _validate_kind(value: Any) -> str:
    if value not in CHECKPOINT_KINDS:
        raise ChatDocSettingsError(
            "context_checkpoint_kind", "context_checkpoint_kind must be one of " + ", ".join(CHECKPOINT_KINDS) + ".",
        )
    return value


def save_settings(user_id: str, doc_id: str, patch: dict, *, project_id: Optional[str]) -> dict:
    """Validate and store the sent fields only, then answer a fresh read.

    The checkpoint is one value of two columns: a seq without a kind is ``include``, clearing the seq clears the
    kind, and a kind alone changes the kind of the checkpoint already set (422 when there is none).
    """
    if not isinstance(patch, dict):
        raise ChatDocSettingsError("body", "The body must be an object.")
    for key in patch:
        if key not in PATCH_FIELDS:
            raise ChatDocSettingsError(key, f"unknown field: {key}.", "unknown_field")
    values: dict = {}
    if "timeout_minutes" in patch:
        minutes = patch["timeout_minutes"]
        if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 10080):
            raise ChatDocSettingsError("timeout_minutes", "timeout_minutes must be null or an integer from 1 to 10080.")
        values["timeout_minutes"] = minutes
        values["timeout_seconds"] = minutes * 60 if minutes is not None else None
    if "timeout_seconds" in patch:
        seconds = patch["timeout_seconds"]
        if seconds is not None and (type(seconds) is not int or not 60 <= seconds <= 604800):
            raise ChatDocSettingsError("timeout_seconds", "timeout_seconds must be null or an integer from 60 to 604800.")
        # Seconds take precedence when both the new and compatibility fields are sent.
        values["timeout_seconds"] = seconds
        values["timeout_minutes"] = (seconds + 59) // 60 if seconds is not None else None
    if "command_timeout_seconds" in patch:
        seconds = patch["command_timeout_seconds"]
        if seconds is not None and (type(seconds) is not int or not 0 <= seconds <= 1800):
            raise ChatDocSettingsError("command_timeout_seconds", "command_timeout_seconds must be null or an integer from 0 to 1800.")
        values["command_timeout_seconds"] = seconds
    if "card_followup_limit" in patch:
        count = patch["card_followup_limit"]
        if count is not None and (type(count) is not int or not 0 <= count <= CARD_FOLLOWUP_MAX):
            raise ChatDocSettingsError(
                "card_followup_limit", f"card_followup_limit must be null or an integer from 0 to {CARD_FOLLOWUP_MAX}.")
        values["card_followup_limit"] = count
    if "provider_id" in patch:
        values["provider_id"] = _validate_provider(patch["provider_id"], project_id, user_id)
    if "context_checkpoint_seq" in patch:
        seq = _validate_checkpoint(patch["context_checkpoint_seq"], doc_id)
        values["context_checkpoint_seq"] = seq
        if seq is None:
            values["context_checkpoint_kind"] = None
        else:
            values["context_checkpoint_kind"] = _validate_kind(patch.get("context_checkpoint_kind", CHECKPOINT_KIND_DEFAULT))
    elif "context_checkpoint_kind" in patch:
        kind = _validate_kind(patch["context_checkpoint_kind"])
        if (store.get(user_id, doc_id) or {}).get("context_checkpoint_seq") is None:
            raise ChatDocSettingsError(
                "context_checkpoint_kind", "There is no checkpoint in this chat to change.", "no_checkpoint",
            )
        values["context_checkpoint_kind"] = kind
    store.upsert(user_id, doc_id, values)
    return get_settings(user_id, doc_id)


def card_followup_limit_safe(user_id: Optional[str], doc_id: Optional[str]) -> int:
    """F95 카드 후속 처리 of this chat: how many wake-ups a card run it started may use (0 = 안 함).

    Never raises: an unreadable or missing value is the default (3)."""
    if not user_id or not doc_id:
        return CARD_FOLLOWUP_DEFAULT
    try:
        value = (store.get(user_id, doc_id) or {}).get("card_followup_limit")
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat card follow-up read failed doc=%s user=%s", doc_id, user_id, exc_info=True)
        return CARD_FOLLOWUP_DEFAULT
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= CARD_FOLLOWUP_MAX:
        return CARD_FOLLOWUP_DEFAULT
    return value


def checkpoint_safe(user_id: Optional[str], doc_id: Optional[str]) -> Optional[tuple[int, bool]]:
    """The chat's checkpoint as ``(seq, include)`` for the context paths, or None.

    Never raises: no checkpoint on any failure.
    """
    if not user_id or not doc_id:
        return None
    try:
        row = store.get(user_id, doc_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat checkpoint read failed doc=%s user=%s", doc_id, user_id, exc_info=True)
        return None
    seq = (row or {}).get("context_checkpoint_seq")
    if not (isinstance(seq, int) and not isinstance(seq, bool) and seq >= 1):
        return None
    return seq, (row or {}).get("context_checkpoint_kind", "timeout_minutes") != "exclude"


def checkpoint_seq_safe(user_id: Optional[str], doc_id: Optional[str]) -> Optional[int]:
    """The chat's checkpoint seq (whatever its kind), or None. Never raises."""
    checkpoint = checkpoint_safe(user_id, doc_id)
    return checkpoint[0] if checkpoint else None


def context_window(
    user_id: Optional[str],
    doc_id: str,
    settings: dict,
    *,
    head_seq_of: Callable[[str], int],
) -> dict:
    """The one window both context paths send: mode, limit, ``after_seq``, ``folded`` and the applied checkpoint.

    ``head_seq_of`` is the caller's own head reader, called only when the window counts back from the head.
    ``checkpoint_seq`` / ``checkpoint_kind`` are set only when a checkpoint actually decided the window.
    """
    mode = settings["context_mode"]
    turns = int(settings.get("checkpoint_max_turns", 5) if mode == "checkpoint_recent" else settings["context_turns"])
    checkpoint = checkpoint_safe(user_id, doc_id) if mode in ("checkpoint", "checkpoint_recent") else None
    seq, include = checkpoint if checkpoint else (None, True)
    head_seq = head_seq_of(doc_id) if chat_settings_service.window_needs_head(mode, seq) else 0
    after_seq, folded = chat_settings_service.resolve_context_window(
        head_seq=head_seq, mode=mode, turns=turns, checkpoint_seq=seq, checkpoint_include=include,
    )
    return {
        "mode": mode,
        "through_seq": head_seq if chat_settings_service.window_needs_head(mode, seq) else None,
        "turns": turns,
        "limit": chat_settings_service.context_turn_limit(mode, turns, seq),
        "after_seq": after_seq,
        "folded": folded,
        "checkpoint_seq": seq,
        "checkpoint_kind": None if seq is None else ("include" if include else "exclude"),
    }
