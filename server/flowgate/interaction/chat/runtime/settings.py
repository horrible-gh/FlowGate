"""Per-user chat settings and the conversation context window.

Three things live here and nowhere else:

* **The numbers.** the earlier implementation is the single source of truth for the minimum, maximum,
  default and preset turn counts, and for the two enum domains.  No other module —
  and no screen, and no schema (DB0011 §0) — restates them; the maximum is *derived*
  from the read-side page cap rather than typed a second time, so the day that cap
  moves this one moves with it.
* **Reading and saving.**  ``resolve_chat_settings`` is deliberately the only reader,
  shared by the settings endpoint and the two mention paths. Two readers
  with two different repairs would show the user one value and apply another.
* **The window.**  ``resolve_context_window`` turns (head, mode, N) into the
  invocation-local ``after_seq`` and the number of older turns folded before that window.
  A persisted provider read cursor is delivery/audit state, not cross-invocation model memory.

Note the asymmetry between the two directions, which is intended (scenario 8):
an unknown value *arriving* in a PATCH is rejected with 422, but an unknown value
already *sitting* in storage is quietly replaced by its default on the way out.  A
setting must never be able to stop someone from talking to an AI.

adds a second, independent per-user setting --
``source_access_mode`` -- living in its own ``user_chat_source_access`` storage
(the design: kept separate so this table's own ``is_default``/legacy-migration
meaning is never touched by it). :func:`resolve_chat_settings` merges the two
storages on read; :func:`save_chat_settings` writes each patched half to its own
storage inside one transaction when both arrive together. The
``edit_once`` one-shot claim state machine (claim/commit/rollback) itself lives in
``db.user_chat_source_access`` and ``token_service``; this module only owns the
stale/corrupted-marker recovery sweep (func:`recover_stale_claim`)
and the settings-read/PATCH contract around it.

(ported to v0.2 as the earlier change the earlier implementation) adds a third independent per-user
setting -- ``command_policy`` (chat command execution: always_approve / user_approval /
reject, default user_approval) -- in its own ``user_chat_command_policy`` storage for the
same reason as the source mode:
saving it alone must never create (or change) the ``user_chat_settings`` row that
``is_default`` reads. The three existing fields keep their values, domains and
precedence untouched.

The chat execution limits (``timeout_seconds``, ``command_timeout_seconds``,
``card_followup_limit``) are one value per user in ``user_chat_execution_limits``, and
the chat AI (``provider_id``) is one value per user and Flow in
``user_chat_flow_provider``; both stay out of ``user_chat_settings`` for the same reason.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from flowgate.interaction.chat.repository import chat_edge_calls as edge_call_store
from flowgate.interaction.chat.repository import user_chat_case_self_check as case_self_check_store
from flowgate.interaction.chat.repository import user_chat_command_policy as command_policy_store
from flowgate.interaction.chat.repository import user_chat_commit_style as commit_style_store
from flowgate.interaction.chat.repository import user_chat_edge_level as edge_level_store
from flowgate.interaction.chat.repository import user_chat_execution_limits as execution_limits_store
from flowgate.interaction.chat.repository import user_chat_flow_provider as flow_provider_store
from flowgate.interaction.chat.repository import user_chat_settings as chat_settings_store
from flowgate.interaction.chat.repository import user_chat_source_access as source_access_store
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.settings.repository import system_settings as system_settings_store
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.shared import commit_style

_log = logging.getLogger(__name__)

# -- the earlier implementation numeric parameters -------------------------------------------
CONTEXT_TURNS_MIN = 1
# Rev.4: no longer derived from TURN_LIMIT_MAX (the per-read page size of the
# conversation query).  Context turns are a *selection* range, so the cap is its own
# number; a stored column has no CHECK on it, so raising it needs no migration.
CONTEXT_TURNS_MAX = 999
CONTEXT_TURNS_DEFAULT = 20
# Drawn in the list; never used to decide anything.
CONTEXT_TURNS_PRESETS = (5, 10, 15)

# -- the earlier implementation enumerated parameters ----------------------------------------
# Byte-for-byte the strings the browser already keeps in localStorage.  Renaming them
# on the way in would buy one translation table, and that table is the accident.
SEND_ACTION_DOMAIN = ("copy_mention", "invoke_ai", "none")
SEND_ACTION_DEFAULT = "none"
# "checkpoint" = the chat's context checkpoint decides the window (message menu: from this
# message / from the next one). Without a checkpoint, checkpoint-only mode sends
# CONTEXT_CHECKPOINT_FALLBACK_TURNS; checkpoint_recent sends the configured last X turns.
CONTEXT_MODE_DOMAIN = ("recent", "all", "checkpoint", "checkpoint_recent")
CONTEXT_MODE_DEFAULT = "checkpoint_recent"
CONTEXT_CHECKPOINT_FALLBACK_TURNS = 5

# -- the design domain -- kept in its own separate storage ------
# "execute" sits between read_only and edit -- the chat may run FlowGate
# commands (its user's command policy applies) but never edits source or documents.
SOURCE_ACCESS_DOMAIN = ("read_only", "execute", "edit", "edit_once")
SOURCE_ACCESS_DEFAULT = "read_only"

# -- chat command execution policy -- its own storage too ----------
COMMAND_POLICY_DOMAIN = ("always_approve", "user_approval", "reject")
COMMAND_POLICY_DEFAULT = "user_approval"

# -- the chat AI's self-check of test cases is approved at once -- its own storage too --
CASE_SELF_CHECK_AUTO_APPROVE_DEFAULT = False

# -- the edge level: how strictly the chat AI keeps to the order of the steps -- its own storage too --
EDGE_LEVEL_DOMAIN = ("base", "low", "mid", "high")
EDGE_LEVEL_DEFAULT = "base"
# Its name on the screen and in the prompt is one system setting, the same in every language.
EDGE_CONTEXT_NAME_KEY = "chat_edge_context_name"
EDGE_CONTEXT_NAME_DEFAULT = "엣지 컨텍스트"

# -- how the AI writes this person's commit messages -- its own storage too --
# The style is kept while the mode is default; it counts only when the mode is custom and there is text in it.
COMMIT_MODE_DEFAULT, COMMIT_MODE_CUSTOM = "default", "custom"
COMMIT_MODE_DOMAIN = (COMMIT_MODE_DEFAULT, COMMIT_MODE_CUSTOM)
_COMMIT_FIELDS = ("commit_message_mode", "commit_message_style")

# a claim marker older than this is eligible for stale recovery.
ONE_SHOT_CLAIM_STALE_SEC = 600

# The three columns user_chat_settings.upsert owns (the earlier implementation -- restated, not
# imported, from db.user_chat_settings.SETTING_COLUMNS: save_chat_settings must keep
# working against a test double for that store that implements .get()/.upsert() only).
_LEGACY_SETTING_FIELDS = ("send_action", "context_mode", "context_turns", "checkpoint_max_turns")

# Chat execution limits: NULL = default (chat timeout: the run default, command timeout:
# the command's own 300 s, card follow-up: 3).
TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX = 60, 604800
TIMEOUT_MINUTES_MIN, TIMEOUT_MINUTES_MAX = 1, 10080
COMMAND_TIMEOUT_MIN, COMMAND_TIMEOUT_MAX = 0, 1800
CARD_FOLLOWUP_DEFAULT = 3
CARD_FOLLOWUP_MAX = 10
_LIMIT_FIELDS = ("timeout_seconds", "command_timeout_seconds", "card_followup_limit")

# Validation order is fixed so that a request with several bad fields always reports
# the same one. source_access_mode is appended last -- the
# three legacy fields keep their original relative order and error precedence.
PATCH_FIELDS = (*_LEGACY_SETTING_FIELDS, "source_access_mode", "command_policy",
                "timeout_seconds", "timeout_minutes", "command_timeout_seconds", "card_followup_limit",
                "provider_id", "case_self_check_auto_approve", "edge_context_level", *_COMMIT_FIELDS)


class ChatSettingsError(ValueError):
    """A PATCH field the server refuses. Carries the field name so the screen can
    put the message next to the box that is wrong (P0009 scenario 7)."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def defaults() -> dict:
    """The settings of somebody who has never saved.

    ``updated_at`` is None here and NOT NULL in the table on purpose: the null is the
    shape of "there is no row", not the value of a column (DB0011 §2-6). Unchanged by
    -- ``source_access_mode`` lives in its own storage and is merged
    in separately by :func:`resolve_chat_settings`, never inside this dict's own keys.
    """
    return {
        "send_action": SEND_ACTION_DEFAULT,
        "context_mode": CONTEXT_MODE_DEFAULT,
        "context_turns": CONTEXT_TURNS_DEFAULT,
        "checkpoint_max_turns": 5,
        "updated_at": None,
    }


def domain() -> dict:
    """The limits the response carries so no screen has to hold its own copy."""
    return {
        "send_action": list(SEND_ACTION_DOMAIN),
        "context_mode": list(CONTEXT_MODE_DOMAIN),
        "context_turns_presets": list(CONTEXT_TURNS_PRESETS),
        "context_turns_min": CONTEXT_TURNS_MIN,
        "context_turns_max": CONTEXT_TURNS_MAX,
        "context_checkpoint_fallback_turns": CONTEXT_CHECKPOINT_FALLBACK_TURNS,
        "source_access_mode": list(SOURCE_ACCESS_DOMAIN),
        "command_policy": list(COMMAND_POLICY_DOMAIN),
        "edge_context_level": list(EDGE_LEVEL_DOMAIN),
        "commit_message_mode": list(COMMIT_MODE_DOMAIN),
        "commit_message_style_max": commit_style.STYLE_MAX,
    }


def resolve_command_policy(user_id: Optional[str]) -> str:
    """the stored command policy, repaired to the default on the way out.

    Never raises -- like every other setting, a broken row must not stop a chat.
    """
    if not user_id:
        return COMMAND_POLICY_DEFAULT
    try:
        row = command_policy_store.get(user_id)
    except Exception:
        _log.warning("chat command policy unavailable; using default (user_id=%s)", user_id)
        return COMMAND_POLICY_DEFAULT
    return _normalize_enum((row or {}).get("command_policy"), COMMAND_POLICY_DOMAIN, COMMAND_POLICY_DEFAULT)


def case_self_check_auto_approve(user_id: Optional[str]) -> bool:
    """Whether this person's chats approve a test case self-check at once. Never raises: off when it cannot be read."""
    if not user_id:
        return CASE_SELF_CHECK_AUTO_APPROVE_DEFAULT
    try:
        row = case_self_check_store.get(user_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat case self-check setting unavailable; using default (user_id=%s)", user_id)
        return CASE_SELF_CHECK_AUTO_APPROVE_DEFAULT
    return (row or {}).get("auto_approve") == 1


def edge_level_for_call(user_id: Optional[str]) -> tuple[str, bool]:
    """``(level, fallback)`` of the person's chats; ``fallback``: it could not be read, so there is no level (base).
    Never raises."""
    if not user_id:
        return EDGE_LEVEL_DEFAULT, False
    try:
        row = edge_level_store.get(user_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge level unavailable; using default (user_id=%s)", user_id)
        return EDGE_LEVEL_DEFAULT, True
    level = row.get("level") if row else EDGE_LEVEL_DEFAULT
    return (level, False) if level in EDGE_LEVEL_DOMAIN else (EDGE_LEVEL_DEFAULT, True)


def _commit_fields(row: Optional[dict]) -> dict:
    row = row or {}
    return {
        "commit_message_mode": _normalize_enum(row.get("mode"), COMMIT_MODE_DOMAIN, COMMIT_MODE_DEFAULT),
        "commit_message_style": str(row.get("style_text") or ""),
    }


def commit_message_settings(user_id: Optional[str]) -> dict:
    """The mode and the written style of the person's commit messages. Never raises: the default when they cannot be
    read."""
    if not user_id:
        return _commit_fields(None)
    try:
        return _commit_fields(commit_style_store.get(user_id))
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat commit message style unavailable; using default (user_id=%s)", user_id)
        return _commit_fields(None)


def commit_style_for_call(user_id: Optional[str]) -> str:
    """The style the AI writes this person's commit messages in, or "" for the default."""
    saved = commit_message_settings(user_id)
    return saved["commit_message_style"].strip() if saved["commit_message_mode"] == COMMIT_MODE_CUSTOM else ""


def edge_context_name() -> str:
    """The name of the edge level setting, on one line; the default when it is blank or cannot be read."""
    try:
        name = system_settings_store.get_value(EDGE_CONTEXT_NAME_KEY)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge context name unavailable; using default")
        name = None
    return " ".join(str(name or "").split()) or EDGE_CONTEXT_NAME_DEFAULT


def _limit_value(value: Any, low: int, high: int) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def execution_limits_safe(user_id: Optional[str]) -> dict:
    """The user's chat execution limits for the run paths (None = default). Never raises."""
    limits = {field: None for field in _LIMIT_FIELDS}
    if not user_id:
        return limits
    try:
        row = execution_limits_store.get(user_id) or {}
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat execution limits unavailable; using defaults (user_id=%s)", user_id)
        return limits
    limits["timeout_seconds"] = _limit_value(row.get("timeout_seconds"), TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX)
    limits["command_timeout_seconds"] = _limit_value(
        row.get("command_timeout_seconds"), COMMAND_TIMEOUT_MIN, COMMAND_TIMEOUT_MAX)
    limits["card_followup_limit"] = _limit_value(row.get("card_followup_limit"), 0, CARD_FOLLOWUP_MAX)
    return limits


def card_followup_limit_safe(user_id: Optional[str]) -> int:
    """How many wake-ups a card run started from a chat may use (0 = off). Never raises."""
    value = execution_limits_safe(user_id)["card_followup_limit"]
    return CARD_FOLLOWUP_DEFAULT if value is None else value


def flow_provider_safe(user_id: Optional[str], project_id: Optional[str], group_id: Optional[str]) -> Optional[str]:
    """The AI picked in this Flow, or None (= the user's default AI). Never raises."""
    if not user_id or not project_id or not group_id:
        return None
    try:
        row = flow_provider_store.get(user_id, project_id, group_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat flow AI unavailable; using the default AI (user_id=%s)", user_id)
        return None
    value = (row or {}).get("provider_id")
    return value if isinstance(value, str) and value else None


def flow_provider_for_run(user_id: Optional[str], project_id: Optional[str], group_id: Optional[str]) -> Optional[str]:
    """The Flow's AI for a run started without the screen (card follow-up), or None.

    None when the stored AI can no longer be selected in the project (disabled, taken out of
    the project's AI list, not runnable for this user): the run then starts on the user's
    default AI instead of being refused by admission. The stored pick itself is kept so the
    screen can still say which AI it was. Never raises.
    """
    provider_id = flow_provider_safe(user_id, project_id, group_id)
    if provider_id is None:
        return None
    from flowgate.account.settings.ai import service as ai_settings_service

    try:
        selectable = ai_settings_service.selectable_provider(project_id, provider_id, user_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat flow AI could not be checked; using the default AI (user_id=%s)", user_id)
        return None
    return provider_id if selectable is not None else None


def default_provider_for_run(user_id: Optional[str], project_id: Optional[str]) -> Optional[str]:
    """The AI the chat screen shows as my default in this project, for a run started without the screen.

    The same value as the runtime provider list the screen reads (``list_runtime_providers``'s
    ``default_provider_id``): my own runnable AI when it is my default, else the project's default
    for me. Passed to admission as an explicit choice, because admission without one starts on the
    system AI chain and leaves my own AI out. None when it cannot be read. Never raises.
    """
    if not user_id or not project_id:
        return None
    from flowgate.account.settings.ai import service as ai_settings_service

    try:
        personal = ai_settings_service.personal_selectable(user_id)
        mine = ai_settings_service.personal_default_id(user_id, personal)
        if mine:
            return mine
        value = ai_settings_service.resolve_effective(project_id, user_id).get("default_provider_id")
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat default AI could not be read; admission picks it (user_id=%s)", user_id)
        return None
    return value if isinstance(value, str) and value else None


def _normalize_enum(value: Any, allowed: tuple[str, ...], fallback: str) -> str:
    if value is None:
        return fallback
    return value if value in allowed else fallback


def _normalize_turns(value: Any) -> int:
    """Repair a stored turn count on the way out.

    Above the cap the value is pulled *down to the cap*; below the floor it goes back
    to the default.  The two are not symmetric because their causes are not: a value
    over the cap is what a lowered cap leaves behind, and "as many as possible" is
    still the closest reading of that person's intent.  A value under the floor (0,
    negative, or a string that SQLite's affinity rules let through the CHECK -- DB0011
    §2-7) is not a shrunken domain, it is a wrong value, and pulling it up to 1 would
    silently freeze them at "the last single turn", which nobody chose.
    """
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return CONTEXT_TURNS_DEFAULT
    if value < CONTEXT_TURNS_MIN:
        return CONTEXT_TURNS_DEFAULT
    if value > CONTEXT_TURNS_MAX:
        return CONTEXT_TURNS_MAX
    return value


def resolve_chat_settings(user_id: Optional[str], scope: Optional[tuple[str, str]] = None) -> tuple[dict, bool]:
    """Return (settings, is_default) for a user.

    Only the odd field is reverted -- a broken ``context_mode`` does not drag
    ``send_action`` back to its default with it (scenario 17). And the repair
    stays in memory: if reading wrote its correction back, the value that caused the
    trouble would already be gone by the time anybody looked at the table.

    ``source_access_mode`` is read from its own storage and merged in
    (while a call that took the edit-once may still edit, it is ``edit_once``)
    on every path below, including both "never saved" branches -- its presence must
    never depend on whether a ``user_chat_settings`` row exists, and ``is_default``
    below is computed from that legacy row alone, exactly as before this T.
    """
    merged = {
        "source_access_mode": (
            source_access_store.shown_source_access_mode(user_id, *scope) if user_id and scope else SOURCE_ACCESS_DEFAULT
        ),
        "command_policy": resolve_command_policy(user_id),
        "case_self_check_auto_approve": case_self_check_auto_approve(user_id),
        "edge_context_level": edge_level_for_call(user_id)[0],
        **commit_message_settings(user_id),
        **execution_limits_safe(user_id),
    }
    if scope:
        merged["provider_id"] = flow_provider_safe(user_id, *scope)

    if not user_id:
        # Nobody to look up. Same treatment as somebody who has never saved, rather
        # than a second set of defaults living somewhere else.
        return {**defaults(), **merged}, True

    row = chat_settings_store.get(user_id)
    if row is None:
        return {**defaults(), **merged}, True

    return {
        "send_action": _normalize_enum(
            row.get("send_action"), SEND_ACTION_DOMAIN, SEND_ACTION_DEFAULT
        ),
        "context_mode": _normalize_enum(
            row.get("context_mode"), CONTEXT_MODE_DOMAIN, CONTEXT_MODE_DEFAULT
        ),
        "context_turns": _normalize_turns(row.get("context_turns")),
        "checkpoint_max_turns": _normalize_turns(row.get("checkpoint_max_turns", 5)),
        "updated_at": row.get("updated_at"),
        **merged,
    }, False


def resolve_chat_settings_safe(user_id: Optional[str], scope: Optional[tuple[str, str]] = None) -> dict:
    """Settings for the mention paths, which must never fail because of a setting.

    A failed lookup here would surface to the user as "the chat stopped working", with
    nothing anywhere pointing at the settings table as the cause (the earlier implementation, the design
    §3-4).  One warning line per request -- a stack trace per call would bury the very
    line that explains it.
    """
    try:
        settings, _is_default = resolve_chat_settings(user_id, scope)
        return settings
    except Exception:
        _log.warning("chat settings unavailable; falling back to defaults (user_id=%s)", user_id)
        fallback = defaults()
        fallback["source_access_mode"] = SOURCE_ACCESS_DEFAULT
        fallback["command_policy"] = COMMAND_POLICY_DEFAULT
        fallback["case_self_check_auto_approve"] = CASE_SELF_CHECK_AUTO_APPROVE_DEFAULT
        fallback["edge_context_level"] = EDGE_LEVEL_DEFAULT
        fallback.update(_commit_fields(None))
        fallback.update({field: None for field in _LIMIT_FIELDS})
        if scope:
            fallback["provider_id"] = None
        return fallback


def _range_error(field: str, low: int, high: int) -> ChatSettingsError:
    return ChatSettingsError(field, f"{field} must be null or an integer from {low} to {high}.")


def _check_limit(field: str, value: Any, low: int, high: int) -> Optional[int]:
    if value is not None and (type(value) is not int or not low <= value <= high):
        raise _range_error(field, low, high)
    return value


def _check_provider(value: Any, user_id: Optional[str], scope: Optional[tuple[str, str]]) -> Optional[str]:
    if scope is None:
        raise ChatSettingsError("provider_id", "project_id and group_id are required.")
    if value is not None and not isinstance(value, str):
        raise ChatSettingsError("provider_id", "provider_id must be a string or null.")
    value = (value or "").strip()
    if not value:
        return None
    from flowgate.account.settings.ai import service as ai_settings_service

    try:
        selectable = ai_settings_service.selectable_provider(scope[0], value, user_id)
    except LookupError:
        selectable = None
    if selectable is None:
        raise ChatSettingsError("provider_id", "provider_id is not an AI you can select in this project.")
    return value


def _limit_values(patch: dict) -> dict:
    """The execution limits a PATCH sets, normalized (seconds win over the minutes alias)."""
    values: dict = {}
    if "timeout_minutes" in patch:
        minutes = _check_limit("timeout_minutes", patch["timeout_minutes"], TIMEOUT_MINUTES_MIN, TIMEOUT_MINUTES_MAX)
        values["timeout_seconds"] = minutes * 60 if minutes is not None else None
    if "timeout_seconds" in patch:
        values["timeout_seconds"] = _check_limit(
            "timeout_seconds", patch["timeout_seconds"], TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX)
    if "command_timeout_seconds" in patch:
        values["command_timeout_seconds"] = _check_limit(
            "command_timeout_seconds", patch["command_timeout_seconds"], COMMAND_TIMEOUT_MIN, COMMAND_TIMEOUT_MAX)
    if "card_followup_limit" in patch:
        values["card_followup_limit"] = _check_limit(
            "card_followup_limit", patch["card_followup_limit"], 0, CARD_FOLLOWUP_MAX)
    return values


def _check_commit_style(value: Any) -> None:
    if not isinstance(value, str):
        raise ChatSettingsError("commit_message_style", "commit_message_style must be a string.")
    if len(value) > commit_style.STYLE_MAX:
        raise ChatSettingsError(
            "commit_message_style", f"commit_message_style must be at most {commit_style.STYLE_MAX} characters.")
    if commit_style.has_control(value):
        raise ChatSettingsError("commit_message_style", "commit_message_style must not contain control characters.")


def validate_patch(patch: dict, *, user_id: Optional[str] = None, scope: Optional[tuple[str, str]] = None) -> dict:
    """Raise ChatSettingsError on the first bad field, in PATCH_FIELDS order.

    Unknown keys are refused rather than ignored.  Silently dropping one is how "I
    saved it and nothing changed" happens, and that has no trace to follow afterwards.

    Returns the normalized execution limits and ``provider_id`` the PATCH sets.
    """
    for key in patch:
        if key not in PATCH_FIELDS:
            raise ChatSettingsError(key, f"unknown field: {key}.")

    values: dict = {}
    for field in PATCH_FIELDS:
        if field not in patch:
            continue
        value = patch[field]
        if field in ("timeout_seconds", "timeout_minutes", "command_timeout_seconds", "card_followup_limit"):
            _limit_values({field: value})
            continue
        if field == "provider_id":
            values["provider_id"] = _check_provider(value, user_id, scope)
            continue
        if value is None:
            raise ChatSettingsError(field, f"{field} must not be null.")
        if field == "send_action" and value not in SEND_ACTION_DOMAIN:
            raise ChatSettingsError(
                field,
                "send_action must be one of " + ", ".join(SEND_ACTION_DOMAIN) + ".",
            )
        if field == "context_mode" and value not in CONTEXT_MODE_DOMAIN:
            raise ChatSettingsError(
                field,
                "context_mode must be one of " + ", ".join(CONTEXT_MODE_DOMAIN) + ".",
            )
        if field in ("context_turns", "checkpoint_max_turns"):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ChatSettingsError(field, "context_turns must be an integer.")
            if value < CONTEXT_TURNS_MIN or value > CONTEXT_TURNS_MAX:
                # The two numbers come from §1 rather than the sentence, so the message
                # cannot outlive the limits it describes.
                raise ChatSettingsError(
                    field,
                    f"context_turns must be between {CONTEXT_TURNS_MIN} "
                    f"and {CONTEXT_TURNS_MAX}.",
                )
        if field == "source_access_mode" and value not in SOURCE_ACCESS_DOMAIN:
            raise ChatSettingsError(
                field,
                "source_access_mode must be one of " + ", ".join(SOURCE_ACCESS_DOMAIN) + ".",
            )
        if field == "command_policy" and value not in COMMAND_POLICY_DOMAIN:
            raise ChatSettingsError(
                field,
                "command_policy must be one of " + ", ".join(COMMAND_POLICY_DOMAIN) + ".",
            )
        if field == "case_self_check_auto_approve" and not isinstance(value, bool):
            raise ChatSettingsError(field, "case_self_check_auto_approve must be true or false.")
        if field == "edge_context_level" and value not in EDGE_LEVEL_DOMAIN:
            raise ChatSettingsError(
                field,
                "edge_context_level must be one of " + ", ".join(EDGE_LEVEL_DOMAIN) + ".",
            )
        if field == "commit_message_mode" and value not in COMMIT_MODE_DOMAIN:
            raise ChatSettingsError(
                field,
                "commit_message_mode must be one of " + ", ".join(COMMIT_MODE_DOMAIN) + ".",
            )
        if field == "commit_message_style":
            _check_commit_style(value)
    values.update(_limit_values(patch))
    return values


def save_chat_settings(user_id: Optional[str], patch: dict, scope: Optional[tuple[str, str]] = None) -> dict:
    """Validate, write the sent columns only, and answer with a fresh read.

    An empty patch writes nothing and creates nothing -- an all-defaults row would flip
    ``is_default`` to false and shut the [on send] hand-over down for good (DB0011 §3-3).
    The response is re-read rather than echoed back so that a value the server had to
    repair shows up on the screen immediately (scenario 5).

    ``source_access_mode`` is written to its own storage. When a PATCH
    carries both a legacy field and ``source_access_mode``, both writes happen inside one
    ``store.transaction()`` so they land or fail together. A source-only
    PATCH never touches (and never creates) the ``user_chat_settings`` row (the earlier implementation,
    §12.2) -- ``source_access_store.upsert`` is called on its own, outside any legacy
    upsert call.

    A saved mode also narrows the user's chat calls still answering in that Flow: once read is saved, none of them
    changes the source any more. A wider mode is for the next call; a running one never gains anything.
    """
    values = validate_patch(patch, user_id=user_id, scope=scope)
    if "source_access_mode" in patch and scope is None:
        raise ChatSettingsError("source_access_mode", "project_id and group_id are required.")
    if patch and user_id:
        # Split mixed patches here so the store only needs to provide get and upsert.
        legacy_patch = {key: patch[key] for key in _LEGACY_SETTING_FIELDS if key in patch}
        source_mode = patch.get("source_access_mode")
        command_policy = patch.get("command_policy")
        self_check_auto = patch.get("case_self_check_auto_approve")
        edge_level = patch.get("edge_context_level")
        commit_fields = {key: patch[key] for key in _COMMIT_FIELDS if key in patch}
        limits = {key: values[key] for key in _LIMIT_FIELDS if key in values}
        if (legacy_patch or source_mode is not None or command_policy is not None or self_check_auto is not None
                or edge_level is not None or commit_fields or limits or "provider_id" in values):
            now = now_iso()
            with get_store().transaction():
                if legacy_patch:
                    chat_settings_store.upsert(
                        user_id,
                        columns=legacy_patch,
                        unset_columns=defaults(),
                        updated_at=now,
                    )
                if source_mode is not None:
                    source_access_store.upsert(user_id, *scope, source_mode, now)
                    # before the running calls are narrowed: a call that carries an edit-once on is stored either before
                    # this (and is narrowed below) or finds the carry closed.
                    edge_call_store.close_carries(user_id, scope[1], now)
                    db_tokens.narrow_chat_grants(user_id, *scope, source_mode)
                if command_policy is not None:
                    # own storage; a command-only PATCH leaves the legacy
                    # row (and therefore is_default) exactly as it was.
                    command_policy_store.upsert(user_id, command_policy, now)
                if self_check_auto is not None:
                    case_self_check_store.upsert(user_id, self_check_auto, now)
                if edge_level is not None:
                    # own storage: the saved mode and its edit-once claim stay as they are.
                    edge_level_store.upsert(user_id, edge_level, now)
                if commit_fields:
                    # own storage; the half that was not sent stays as it is saved.
                    saved = {**_commit_fields(commit_style_store.get(user_id)), **commit_fields}
                    commit_style_store.upsert(
                        user_id, saved["commit_message_mode"], saved["commit_message_style"], now)
                if limits:
                    execution_limits_store.upsert(user_id, limits, now)
                if "provider_id" in values:
                    flow_provider_store.upsert(user_id, *scope, values["provider_id"], now)
            if source_mode is not None:
                _apply_mode_to_running_calls(user_id, scope)
    # Only a PATCH that saves the source mode answers after the one-shot claim sweep; saving
    # the AI, the limits or the other settings leaves the edit_once claim state as it was.
    return settings_response(user_id, scope, recover="source_access_mode" in patch)


def _apply_mode_to_running_calls(user_id: str, scope: tuple[str, str]) -> None:
    """After the save: a call whose token was stored while the save was open gets the mode too, and commands the
    narrowed calls may not run any more are stopped. The tokens are already narrowed, so a failed stop is only logged:
    such a command ends with its run."""
    mode = source_access_store.resolve_source_access_mode(user_id, *scope)
    run_ids = db_tokens.narrow_chat_grants(user_id, *scope, mode)
    from flowgate.interaction.chat.session import commands  # lazy: commands reads these settings
    for run_id in run_ids:
        try:
            commands.stop_disallowed(run_id)
        except Exception:
            _log.warning("chat commands of run %s were not stopped after the mode changed", run_id, exc_info=True)


def settings_response(user_id: Optional[str], scope: Optional[tuple[str, str]] = None, *,
                      recover: bool = True) -> dict:
    """The envelope both /me/chat-settings verbs answer with (scenario 1).

    With ``recover`` (GET, and a PATCH that saves ``source_access_mode``) it runs the
    stale/corrupted one-shot claim recovery sweep for this user before reading, so a claim
    nobody will ever commit (a dead worker, a crashed tab) does not keep blocking a fresh
    ``edit_once`` claim forever.
    """
    if recover and user_id and scope:
        recover_stale_claim(user_id, *scope)
    settings, is_default = resolve_chat_settings(user_id, scope)
    stored_defaults = defaults()
    stored_defaults.pop("updated_at", None)
    stored_defaults["source_access_mode"] = SOURCE_ACCESS_DEFAULT
    stored_defaults["command_policy"] = COMMAND_POLICY_DEFAULT
    stored_defaults["case_self_check_auto_approve"] = CASE_SELF_CHECK_AUTO_APPROVE_DEFAULT
    stored_defaults["edge_context_level"] = EDGE_LEVEL_DEFAULT
    stored_defaults.update(_commit_fields(None))
    stored_defaults.update({field: None for field in _LIMIT_FIELDS})
    if scope:
        stored_defaults["provider_id"] = None
    return {
        "ok": True,
        "settings": settings,
        "source_access_scope": {"project_id": scope[0], "group_id": scope[1]} if scope else None,
        "is_default": is_default,
        "defaults": stored_defaults,
        "domain": domain(),
        "edge_context": {"name": edge_context_name()},
    }


def _is_stale(claimed_at: Optional[str]) -> bool:
    """True once ``claimed_at`` is at least :data:`ONE_SHOT_CLAIM_STALE_SEC` old."""
    if not claimed_at:
        return False
    try:
        stamp = datetime.fromisoformat(claimed_at)
    except ValueError:
        # An unparsable timestamp cannot be a fresh claim either; treat it as stale
        # rather than let a corrupted value block recovery forever.
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - stamp).total_seconds()
    return age >= ONE_SHOT_CLAIM_STALE_SEC


def recover_stale_claim(user_id: str, project_id: str, group_id: str) -> str:
    """Classify and repair one stale/corrupted ``edit_once`` claim marker.

    Returns one of ``NOTHING_TO_DO``, ``B_TYPE_CLEANED``, ``MISSING_RECOVERED``,
    ``REVOKED_RECOVERED``, ``LIVE_REVOKED``, ``CONSUMED_MARKER_CLEANED`` -- tests and
    callers that need to see which branch ran can inspect it; nothing here raises for
    an ordinary AVAILABLE row.

    Called from :func:`settings_response` (GET, and a PATCH that saves the source mode)
    and from ``token_service.issue()``'s
    pre-claim step -- no other call site should be added; both already
    reach every user who could be looking at a stuck claim.
    """
    row = source_access_store.get(user_id, project_id, group_id)
    if row is None:
        return "NOTHING_TO_DO"

    token_id = row.get("one_shot_token_id")
    claimed_at = row.get("one_shot_claimed_at")
    if token_id is None:
        if claimed_at is None:
            return "NOTHING_TO_DO"  # normal AVAILABLE row
        # B-type corruption (DB0008 §5.2): no token identity survives, so this can
        # never re-arm edit_once -- fail-closed, marker-only cleanup.
        try:
            source_access_store.clear_b_type_marker(user_id, project_id, group_id, now_iso())
        except Exception:
            _log.error(
                "stale_one_shot_claim_recovery_failed user_id=%s recovery=b_type",
                user_id, exc_info=True,
            )
            raise
        return "B_TYPE_CLEANED"

    if not _is_stale(claimed_at):
        return "NOTHING_TO_DO"

    token_rec = db_tokens.get_by_id(token_id)
    if token_rec is None:
        try:
            source_access_store.rollback(token_id, now_iso())
        except Exception:
            _log.error(
                "stale_one_shot_claim_recovery_failed token_id=%s user_id=%s recovery=missing",
                token_id, user_id, exc_info=True,
            )
            raise
        return "MISSING_RECOVERED"
    if token_rec.get("consumed_at"):
        # edit_once must never be re-armed for a token that was genuinely used
        # -- clear the marker only, and flag the invariant
        # this should not normally reach (a CLAIMED row surviving past commit()).
        source_access_store.commit(user_id, project_id, group_id, token_id, now_iso())
        _log.warning(
            "one_shot_marker_on_consumed_token token_id=%s user_id=%s; "
            "marker cleared without re-arming edit_once",
            token_id, user_id,
        )
        return "CONSUMED_MARKER_CLEANED"
    if token_rec.get("revoked_at"):
        try:
            source_access_store.rollback(token_id, now_iso())
        except Exception:
            _log.error(
                "stale_one_shot_claim_recovery_failed token_id=%s user_id=%s recovery=revoked",
                token_id, user_id, exc_info=True,
            )
            raise
        return "REVOKED_RECOVERED"

    # LIVE: ask token_service to revoke it. Its own claim-winner -> rollback wiring
    # performs the marker rollback as soon as *some* caller's revoke
    # actually wins the CAS -- including this one -- so no second rollback call is
    # needed here; re-calling rollback() afterwards would just be a harmless no-op.
    from flowgate.account.identity.tokens import service as token_service

    try:
        token_service.revoke(token_id, reason="chat_one_shot_stale")
    except Exception:
        _log.error(
            "stale_one_shot_claim_recovery_failed token_id=%s user_id=%s recovery=live_revoke",
            token_id, user_id, exc_info=True,
        )
        raise
    refreshed = db_tokens.get_by_id(token_id)
    if refreshed is not None and refreshed.get("consumed_at"):
        # Lost the revoke race to a legitimate consume landing in the same window.
        source_access_store.commit(user_id, project_id, group_id, token_id, now_iso())
        _log.warning(
            "edit_once claim recovery raced a legitimate consume: token %s for user %s",
            token_id, user_id,
        )
        return "CONSUMED_MARKER_CLEANED"
    if refreshed is not None and not refreshed.get("revoked_at"):
        _log.error(
            "stale_one_shot_claim_still_live token_id=%s user_id=%s",
            token_id, user_id,
        )
    return "LIVE_REVOKED"


def _valid_checkpoint(checkpoint_seq: Any) -> bool:
    return isinstance(checkpoint_seq, int) and not isinstance(checkpoint_seq, bool) and checkpoint_seq >= 1


def window_needs_head(mode: str, checkpoint_seq: Optional[int] = None) -> bool:
    """Whether the window depends on the conversation head (so the caller has to read it).

    [all] and a set checkpoint start at a fixed seq; [recent] and [checkpoint] without one count back from the head.
    """
    if mode == "all":
        return False
    if mode == "checkpoint":
        return not _valid_checkpoint(checkpoint_seq)
    return True


def context_turn_limit(mode: str, turns: int, checkpoint_seq: Optional[int] = None) -> Optional[int]:
    """How many turns the window reads at most (None = everything after ``after_seq``)."""
    if mode == "all":
        return None
    if mode == "checkpoint":
        return None if _valid_checkpoint(checkpoint_seq) else CONTEXT_CHECKPOINT_FALLBACK_TURNS
    return turns


def resolve_context_window(
    *,
    head_seq: int,
    mode: str,
    turns: int,
    checkpoint_seq: Optional[int] = None,
    checkpoint_include: bool = True,
) -> tuple[int, int]:
    """Return the invocation-local ``(after_seq, folded)`` context window.

    A provider participant cursor records delivery history, not memory carried by a new
    model invocation, so it does not participate in this calculation.

    the chat's context checkpoint (``chat_doc_settings_service``) applies in the
    [checkpoint] and [checkpoint_recent] modes:

    * checkpoint set, ``checkpoint_include`` (from this message): ``after_seq = seq - 1``
    * checkpoint set, not ``checkpoint_include`` (from the next message): ``after_seq = seq``
    * [checkpoint] without a checkpoint: the last :data:`CONTEXT_CHECKPOINT_FALLBACK_TURNS` turns
    * [checkpoint_recent]: at most the last X (``turns``) turns, also when no checkpoint is set

    [recent] and [all] ignore ``checkpoint_seq`` entirely, so their window is exactly what it was before.
    Turns before the window are folded like any other older turn.
    """
    if mode == "all":
        start = 0
    elif mode in ("checkpoint", "checkpoint_recent"):
        if _valid_checkpoint(checkpoint_seq):
            start = checkpoint_seq - 1 if checkpoint_include else checkpoint_seq
            if mode == "checkpoint_recent":
                start = max(start, head_seq - turns, 0)
        else:
            fallback_turns = turns if mode == "checkpoint_recent" else CONTEXT_CHECKPOINT_FALLBACK_TURNS
            start = max(0, head_seq - fallback_turns)
    else:
        start = max(0, head_seq - turns)
    return start, start
