"""Card run time defaults - copied to a card when it is made (``card_init``, source ``default``); a card with no value
of its own (made before the copy) runs with the runner's own default, else the system's.

A changed own default reaches existing cards only by ``run_defaults_apply`` (POST /me/card-run-defaults/apply).
``code_case_timeout_sec`` is only the first value of a new code case; a saved case keeps its own.
"""
from __future__ import annotations

from typing import Any, Optional

from flowgate.delivery.verify.runs import spec as case_spec
from flowgate.flow.card.settings import fields

SYSTEM = {"time_limit_sec": fields.DEFAULT_TIME_LIMIT_SEC, "verify_run_sec": fields.DEFAULT_VERIFY_RUN_SEC,
          "ai_judge_run_sec": fields.DEFAULT_AI_JUDGE_RUN_SEC,
          "code_case_timeout_sec": case_spec.CASE_TIMEOUT_DEFAULT}
RANGES = {"time_limit_sec": fields.SECOND_RANGES["time_limit_sec"],
          "verify_run_sec": fields.SECOND_RANGES["verify_run_sec"],
          "ai_judge_run_sec": fields.SECOND_RANGES["ai_judge_run_sec"],
          "code_case_timeout_sec": case_spec.CASE_TIMEOUT_RANGE}
NAMES = tuple(SYSTEM)


class InvalidDefault(ValueError):
    def __init__(self, errors: list):
        self.detail = {"code": "invalid_request", "errors": errors}
        super().__init__("invalid_request")


def _repo():
    from flowgate.account.settings.repository import user_card_run_defaults  # noqa: PLC0415
    return user_card_run_defaults


def own(user_id: Optional[str]) -> dict:
    """The user's saved values; None = the system default (also for a row out of range)."""
    try:
        saved = _repo().get(user_id) if user_id else {}
    except Exception:  # noqa: BLE001 - no store / no table yet: the system defaults
        saved = {}
    return _checked(saved)


def effective_in_guard(user_id: Optional[str]) -> dict:
    """``effective`` read inside a Flow guard: a failed read is rolled back to a savepoint (the system's values)."""
    from flowgate.ai.roles.role_reads import isolated_read  # noqa: PLC0415

    try:
        return merged(isolated_read(lambda: _checked(_repo().get(user_id) if user_id else {}), "fg_run_defaults_read"))
    except Exception:  # noqa: BLE001 - no table yet / unreadable: the system defaults
        return dict(SYSTEM)


def _checked(saved: dict) -> dict:
    out = {}
    for name in NAMES:
        value, (low, high) = saved.get(name), RANGES[name]
        out[name] = value if type(value) is int and low <= value <= high else None
    return out


def merged(mine: dict) -> dict:
    """The values a user's own ones (``own``) come to: each null one is the system's."""
    return {name: SYSTEM[name] if mine.get(name) is None else mine[name] for name in NAMES}


def effective(user_id: Optional[str]) -> dict:
    return merged(own(user_id))


def runner(flow_id: Optional[str]) -> Optional[str]:
    """Who runs the Flow's cards: its run's starter (None: no run)."""
    if not flow_id:
        return None
    try:
        from flowgate.flow.graph.store import run_store  # noqa: PLC0415
        run = run_store.active_run(flow_id) or run_store.current_run(flow_id)
    except Exception:  # noqa: BLE001 - no run store: the system defaults
        return None
    return (run or {}).get("started_by") or None


def for_flow(flow_id: Optional[str]) -> dict:
    """The defaults a card of the Flow runs with when it has no value of its own."""
    return effective(runner(flow_id))


def payload(user_id: Optional[str]) -> dict:
    # one read: ``effective`` comes from these very ``values``, never from a second read a PATCH may have changed
    mine = own(user_id)
    return {"values": mine, "system": dict(SYSTEM), "effective": merged(mine),
            "ranges": {name: list(RANGES[name]) for name in NAMES}}


def patch(user_id: str, body: Any) -> dict:
    """Only the given fields; null clears one. Out of range moves to the edge (``clamped``); not an integer: 422."""
    if not isinstance(body, dict):
        raise InvalidDefault([{"field": "body", "reason": "not_an_object"}])
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - set(NAMES))]
    errors += [{"field": key, "reason": "not_an_integer"} for key in NAMES
               if body.get(key) is not None and type(body[key]) is not int]
    if errors:
        raise InvalidDefault(errors)
    values, clamped = {}, False
    for name in NAMES:
        if name not in body:
            continue
        value = body[name]
        if value is not None:
            low, high = RANGES[name]
            if not low <= value <= high:
                value, clamped = max(low, min(high, value)), True
        values[name] = value
    _repo().patch(user_id, values)
    return {**payload(user_id), "clamped": clamped}
