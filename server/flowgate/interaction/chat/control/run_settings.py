"""Chat settings for card placement and roles PATCH.

Run cards expose time_limit_sec (1800..14400) and verify_run_sec (60..1800).
Legacy minute keys are accepted on input and multiplied by 60; responses use only
seconds. Times clamp to boundaries, integers are required (source card); a null time or run count (restart,
verify_max_runs) writes the user's own default again (source default), any other null restores the default.
TS takes the run card's settings but verify_max_runs: restart, time_limit_sec and verify_run_sec (one case run).
The review AI's two choices (review_basis: type | last; after_review_exhausted: continue | stop) are strings and
belong to a work, plan and test card alike; null removes the stored one (the default type / continue again).
Every requested setting is checked before writes and audited in the caller's guard.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.flow.card.settings import fields
from flowgate.flow.card.settings.runtime import flow_access
from flowgate.flow.card.settings import repository
from flowgate.flow.graph.engine.errors import GraphApiError

FIELDS = ("review_count", "restart", "time_limit_sec", "verify_max_runs", "verify_run_sec", "review_basis",
          "after_review_exhausted")
CHOICE_FIELDS = ("review_basis", "after_review_exhausted")      # strings; every other chat setting is an integer
UNAVAILABLE = "chat_card_settings_unavailable"
VIEW_KEYS = ("value", "stored", "default", "choices")


def _invalid(errors: list[dict]) -> GraphApiError:
    return GraphApiError(422, "invalid_request", {"errors": errors}, message="The request does not fit this API.")


def parse(raw: Any, field: str) -> dict:
    """The ``settings`` of a request (absent / null: none), else 422 naming every fault: only ``FIELDS``, each an
    integer or null (``CHOICE_FIELDS``: a string or null). Whether the card has the field and the value is one of its
    choices is judged with the card."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _invalid([{"field": field, "reason": "not_an_object"}])
    raw = {**{fields.setting_input(k, v)[0]: fields.setting_input(k, v)[1]
              for k, v in raw.items() if k in fields.LEGACY_SECONDS},
           **{k: v for k, v in raw.items() if k not in fields.LEGACY_SECONDS}}
    errors = [{"field": f"{field}.{name}", "reason": "not_a_chat_setting", "settings": list(FIELDS)}
              for name in sorted(set(raw) - set(FIELDS))]
    for name in FIELDS:
        value = raw.get(name)
        if name not in raw or value is None:
            continue
        if name in CHOICE_FIELDS:
            if not isinstance(value, str):
                errors.append({"field": f"{field}.{name}", "reason": "not_a_string"})
        elif isinstance(value, bool) or not isinstance(value, int):
            errors.append({"field": f"{field}.{name}", "reason": "not_an_integer"})
    if errors:
        raise _invalid(errors)
    return {name: raw[name] for name in FIELDS if name in raw}


def applicable(kind: Optional[str]) -> list[str]:
    """The chat settings a card of ``kind`` has (in ``FIELDS`` order)."""
    own = {f.name for f in fields.fields_of(kind)}
    return [name for name in FIELDS if name in own]


def view(read: dict) -> dict:
    """``{field: {value, stored, default, choices}}`` of the card settings read (``settings.read``), these fields only."""
    shown = read.get("fields") if isinstance(read.get("fields"), dict) else {}
    return {name: {key: shown[name].get(key) for key in VIEW_KEYS + (("source",) if "source" in shown[name] else ())}
            for name in FIELDS if name in shown}


def values(flow_id: str, node_key: str, kind: Optional[str]) -> dict:
    """``{field: shown value}`` of a card now (stored, else the default; a time field it has not stored: null)."""
    shown = fields.view(kind, repository.values(flow_id, node_key), flow_access.repeat_choices())
    return {name: shown[name]["value"] for name in applicable(kind)}


def check(kind: Optional[str], requested: dict, field: str, choices: Optional[Iterable[int]] = None, user_id=None) -> dict:
    """``{name: value to store or None}`` of ``requested`` for a card of ``kind``, else 422 naming every fault
    (``setting_not_applicable``, or the value check's reason with the field's ``choices``). Nothing is written."""
    own = applicable(kind)
    repeat = tuple(flow_access.repeat_choices(user_id) if choices is None else choices)
    errors, checked = [], {}
    for name, value in requested.items():
        if name not in own:
            errors.append({"field": f"{field}.{name}", "reason": "setting_not_applicable", "card_kind": kind,
                           "applicable_settings": own})
            continue
        if value is None:
            checked[name] = None
            continue
        spec = fields.field_of(kind, name)
        try:
            checked[name] = fields.check_value(spec, value, repeat_choices=repeat,
                                               team_exists=lambda team: flow_access.team_exists(team, user_id),
                                               ai_exists=flow_access.ai_exists)
        except fields.InvalidValue as exc:
            errors.append({"field": f"{field}.{name}", "reason": exc.reason,
                           "choices": fields.choices_of(spec, repeat)})
    if errors:
        raise _invalid(errors)
    return checked


def _state(kind: Optional[str], stored: dict, name: str, choices: tuple) -> dict:
    shown = fields.view(kind, stored, choices).get(name) or {}
    return {"value": shown.get("value"), "stored": bool(shown.get("stored"))}


def write(flow_id: str, node_key: str, kind: Optional[str], requested: dict, user_id: Optional[str],
          field: str = "settings") -> tuple[list[str], dict, dict]:
    """Inside the caller's Flow guard: the checked values written (null: a time field or run count takes the user's own
    default again, any other is removed). Returns ``(changed fields, before, after)`` with each requested field's ``{value, stored}``; the caller moves the version."""
    choices = tuple(flow_access.repeat_choices(user_id))
    checked = check(kind, requested, field, choices, user_id=user_id)
    stored = repository.values(flow_id, node_key)
    before = {name: _state(kind, stored, name, choices) for name in checked}
    changed = []
    mine = None
    for name, value in checked.items():
        if name in fields.SOURCE_FIELDS:
            if value is None:
                if mine is None:
                    from flowgate.flow.card.settings import run_defaults  # noqa: PLC0415
                    mine = run_defaults.effective_in_guard(user_id)
                wrote = repository.put(flow_id, node_key, name, mine[fields.default_name(name)], user_id,
                                       source=repository.DEFAULT)
            else:
                wrote = repository.put(flow_id, node_key, name, value, user_id, source=repository.CARD)
        elif value is None:
            wrote = repository.remove(flow_id, node_key, name)
        else:
            wrote = repository.put(flow_id, node_key, name, value, user_id)
        if wrote:
            changed.append(name)
    stored = repository.values(flow_id, node_key)
    after = {name: _state(kind, stored, name, choices) for name in checked}
    for name, value in checked.items():
        after[name]["clamped"] = name in fields.SECOND_RANGES and value != requested.get(name)
    return changed, before, after


def audit(flow_id: str, node_key: str, requested: Iterable[str], before: dict, after: dict, changed: list[str],
          version: Optional[int], owner: dict, user_id: str) -> list[str]:
    """One ``chat_card_setting_audit`` row per requested field (``owner``: token_id, ai_run_id, chat_doc_id)."""
    from flowgate.interaction.chat.control import card_role_store

    at = card_role_store._now()
    return [card_role_store.write_setting_audit(
        flow_id, node_key, name, before.get(name), after.get(name), name in changed, version, owner.get("token_id"),
        owner.get("ai_run_id"), owner["chat_doc_id"], user_id, at) for name in requested]


def require_available() -> None:
    """409 ``chat_card_settings_unavailable`` until migration 191 (the audit every chat settings change writes)."""
    from flowgate.interaction.chat.control import card_role_store

    try:
        ready = card_role_store.setting_audit_available()
    except Exception:  # noqa: BLE001
        ready = False
    if not ready:
        raise GraphApiError(409, UNAVAILABLE, {}, message="Chat card settings are not available on this server yet.")
