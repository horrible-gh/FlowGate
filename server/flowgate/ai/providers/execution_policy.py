"""AI execution policy: the single source of truth for finite repeat-count ceilings.

The system setting supplies the default ceiling, while a valid personal ceiling
can independently range from 1 to 30. New selections use the current effective
ceiling; stored selections use the full hard range so a valid personal selection
is not silently demoted on read. Features retain their own unlimited (-1) and
disabled (0) semantics.

The system-settings service imports this module for validation. This module
reads the settings repository directly to avoid a circular dependency.
"""
from __future__ import annotations

from flowgate.account.settings.repository import system_settings as _system_settings
from flowgate.infra.db.connection import isolated_read

SETTING_KEY = "ai_repeat_count_max"
REPEAT_COUNT_DEFAULT_MAX = 3
REPEAT_COUNT_MIN_MAX = 1
REPEAT_COUNT_HARD_MAX = 30


def get_user_repeat_count_max(user_id) -> int:
    """The personal finite ceiling: my own value (1..REPEAT_COUNT_HARD_MAX) when set, else the stored default.

    The administrator screen no longer edits ai_repeat_count_max, so it is no
    longer a hidden cap on the personal value — it only supplies the default for a user who has not
    set one. A personal value is accepted in the full 1..30 range (`valid_user_repeat_count_max`).
    """
    if user_id:
        try:
            from flowgate.ai.providers.repository import user_ai_preferences
            own = isolated_read(lambda: user_ai_preferences.get(user_id)["repeat_count_max"], "fg_user_repeat_max")
        except Exception:  # noqa: BLE001 — like get_repeat_count_max, this getter must never fail a caller
            own = None
        if valid_user_repeat_count_max(own):
            return own
    return get_repeat_count_max()


def valid_user_repeat_count_max(value: object) -> bool:
    """Is `value` an acceptable personal max repeat count? An int in 1..REPEAT_COUNT_HARD_MAX (bool excluded)."""
    return type(value) is int and REPEAT_COUNT_MIN_MAX <= value <= REPEAT_COUNT_HARD_MAX


def get_repeat_count_max() -> int:
    """The current effective ceiling N. Never raises.

    A missing row, a legacy/corrupt value ("", "abc", "0", "31", non-numeric) or a
    DB access failure all fall back to REPEAT_COUNT_DEFAULT_MAX silently.
    A settings read failure must not prevent callers from resolving a repeat count, nor abort the transaction they
    are in (``isolated_read``).
    """
    try:
        raw = isolated_read(lambda: _system_settings.get_value(SETTING_KEY), "fg_system_repeat_max")
        if raw is None:
            return REPEAT_COUNT_DEFAULT_MAX
        value = int(str(raw).strip(), 10)
        if not (REPEAT_COUNT_MIN_MAX <= value <= REPEAT_COUNT_HARD_MAX):
            return REPEAT_COUNT_DEFAULT_MAX
        return value
    except Exception:  # noqa: BLE001 — this getter must never fail a caller
        return REPEAT_COUNT_DEFAULT_MAX


def valid_setting_value(value: object) -> bool:
    """Is `value` an acceptable NEW ai_repeat_count_max (save-time range check)?

    Rejects bool explicitly (`True == 1` in Python would otherwise pass as "1"),
    and anything that is not an integer in [REPEAT_COUNT_MIN_MAX, REPEAT_COUNT_HARD_MAX]
    once parsed — "", "abc", "3.5", None, "0", "31" are all rejected.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        candidate = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return False
        try:
            candidate = int(text, 10)
        except ValueError:
            return False
    else:
        return False
    return REPEAT_COUNT_MIN_MAX <= candidate <= REPEAT_COUNT_HARD_MAX


def repeat_count_choices(*, allow_zero: bool, allow_unlimited: bool = True, user_id=None) -> tuple[int, ...]:
    """The full selectable set for one feature, built from the current effective max.

    `allow_unlimited=True` prepends -1 (unlimited), `allow_zero=True` prepends 0
    (no review or restart) — each feature keeps its own existing -1/0 semantics; only the finite tail `1..N` is dynamic.
    Always returns a sorted tuple: -1, then 0, then 1..N.
    """
    values: list[int] = []
    if allow_unlimited:
        values.append(-1)
    if allow_zero:
        values.append(0)
    values.extend(range(1, (get_user_repeat_count_max(user_id) if user_id else get_repeat_count_max()) + 1))
    return tuple(values)


def stored_repeat_count_choices(*, allow_zero: bool, allow_unlimited: bool = True) -> tuple[int, ...]:
    """The set a STORED pick is read back against: -1, 0, then 1..REPEAT_COUNT_HARD_MAX.

    A pick is validated when it is written (against the requester's own ceiling,
    up to 30). Reading it back against the system default instead would silently demote a personal
    pick above that default (e.g. 10 under a default of 3) to "not reviewed" — exactly the hidden cap
    the personal setting must not have. Values outside 1..30 still degrade on read.
    """
    values: list[int] = []
    if allow_unlimited:
        values.append(-1)
    if allow_zero:
        values.append(0)
    values.extend(range(1, REPEAT_COUNT_HARD_MAX + 1))
    return tuple(values)


def valid_repeat_count(value: object, *, allow_zero: bool, allow_unlimited: bool = True) -> bool:
    """Judge by the SAME set `repeat_count_choices` returns — never a separate rule,

    so a validation message built from `repeat_count_choices()` can never name a value
    this function would also accept, or reject a value it lists.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return value in repeat_count_choices(allow_zero=allow_zero, allow_unlimited=allow_unlimited)


def execution_policy_payload(user_id=None) -> dict:
    """The client-facing shape returned by GET /api/v1/ai-invoke/providers."""
    return {
        "repeat_count_max": get_user_repeat_count_max(user_id) if user_id else get_repeat_count_max(),
        "repeat_count_min": REPEAT_COUNT_MIN_MAX,
        "repeat_count_hard_max": REPEAT_COUNT_HARD_MAX,
    }
