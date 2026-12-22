"""Card run time, count and review exhaustion defaults - copied to a card when it is made (``card_init``, source
``default`` for a time or count). A card with
no time of its own (made before the copy) runs with the runner's own default, else the system's; one with no count of its
own runs with the system's.

A changed own default reaches existing cards only by ``run_defaults_apply`` (POST /me/card-run-defaults/apply).
``code_case_timeout_sec`` is only the first value of a new code case; a saved case keeps its own.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.delivery.verify.runs import spec as case_spec
from flowgate.flow.card.settings import fields

SYSTEM = {"time_limit_sec": fields.DEFAULT_TIME_LIMIT_SEC, "verify_run_sec": fields.DEFAULT_VERIFY_RUN_SEC,
          "ai_judge_run_sec": fields.DEFAULT_AI_JUDGE_RUN_SEC,
          "code_case_timeout_sec": case_spec.CASE_TIMEOUT_DEFAULT,
          "verify_max_runs": fields.DEFAULT_VERIFY_MAX_RUNS, "restart": fields.DEFAULT_RESTART_COUNT}
RANGES = {"time_limit_sec": fields.SECOND_RANGES["time_limit_sec"],
          "verify_run_sec": fields.SECOND_RANGES["verify_run_sec"],
          "ai_judge_run_sec": fields.SECOND_RANGES["ai_judge_run_sec"],
          "code_case_timeout_sec": case_spec.CASE_TIMEOUT_RANGE}
NAMES = tuple(SYSTEM)
RUN_COUNTS = ("verify_max_runs",)                       # 1 or more, presets ``fields.VERIFY_RUN_CHOICES``
RESTART = "restart"                                     # one of the user's own repeat choices
# Review count: a repeat choice like restart; its system value is the creator's role group's; never applied to cards.
REVIEW = "review_count"
# A new test card's review count: a repeat choice like ``review_count``, copied at creation only; its system value is
# ``fields.DEFAULT_TEST_REVIEW_COUNT``, never the role group's.
REVIEW_TEST = fields.TEST_REVIEW_DEFAULT_NAME
REVIEWS = (REVIEW, REVIEW_TEST)
# What follows an exhausted review count on a new work / test card (F198): a choice, copied at creation like the
# counts (``card_init.copy_run_times``) and never applied to existing cards. The system's is the card kind's default.
EXHAUSTED = tuple(fields.EXHAUSTED_DEFAULT_NAME.values())
EXHAUSTED_SYSTEM = {name: fields.after_exhausted_default(kind) for kind, name in fields.EXHAUSTED_DEFAULT_NAME.items()}
EXHAUSTED_CHOICES = {name: tuple(fields.field_of(kind, "after_review_exhausted").choices)
                     for kind, name in fields.EXHAUSTED_DEFAULT_NAME.items()}
EDITABLE = NAMES + REVIEWS + EXHAUSTED
COUNT_MAX = 2 ** 31 - 1                                 # the INTEGER column (237) on all three DBs


class InvalidDefault(ValueError):
    def __init__(self, errors: list):
        self.detail = {"code": "invalid_request", "errors": errors}
        super().__init__("invalid_request")


def _repo():
    from flowgate.account.settings.repository import user_card_run_defaults  # noqa: PLC0415
    return user_card_run_defaults


def restart_choices(user_id: Optional[str]) -> tuple:
    """-1, 0, 1..the user's own max repeat count (``flow_access.repeat_choices``)."""
    from flowgate.ai.providers import execution_policy  # noqa: PLC0415
    return execution_policy.repeat_count_choices(allow_zero=True, user_id=user_id)


def _stored_restarts() -> tuple:
    from flowgate.ai.providers import execution_policy  # noqa: PLC0415
    return execution_policy.stored_repeat_count_choices(allow_zero=True)


def own(user_id: Optional[str]) -> dict:
    """The user's saved values; None = the system default (also for a row out of range)."""
    try:
        saved = _repo().get(user_id) if user_id else {}
    except Exception:  # noqa: BLE001 - no store / no table yet: the system defaults
        saved = {}
    return _checked(saved, EDITABLE)


def own_review_in_guard(user_id: Optional[str], name: str = REVIEW) -> Optional[int]:
    """The user's saved review count ``name`` (``REVIEW``, or ``REVIEW_TEST`` for a test card) read inside a Flow guard
    (a failed read rolls back to a savepoint); None: none."""
    from flowgate.ai.roles.role_reads import isolated_read  # noqa: PLC0415

    if not user_id or name not in REVIEWS:
        return None
    try:
        return isolated_read(lambda: _checked(_repo().get(user_id, (name,)), (name,))[name],
                             "fg_run_review_read")
    except Exception:  # noqa: BLE001 - no table / column yet: none saved
        return None


def effective_in_guard(user_id: Optional[str]) -> dict:
    """``effective`` read inside a Flow guard: a failed read is rolled back to a savepoint (the system's values)."""
    from flowgate.ai.roles.role_reads import isolated_read  # noqa: PLC0415

    try:
        return isolated_read(lambda: merged(_checked(_repo().get(user_id) if user_id else {}, EDITABLE),
                                           restart_choices(user_id)),
                             "fg_run_defaults_read")
    except Exception:  # noqa: BLE001 - no table yet / unreadable: the system defaults
        return {**SYSTEM, **EXHAUSTED_SYSTEM}


def _checked(saved: dict, names: Iterable[str] = NAMES) -> dict:
    out = {}
    for name in names:
        value = saved.get(name)
        if name in RANGES:
            low, high = RANGES[name]
            ok = type(value) is int and low <= value <= high
        elif name in EXHAUSTED_CHOICES:
            ok = isinstance(value, str) and value in EXHAUSTED_CHOICES[name]
        elif name == RESTART or name in REVIEWS:
            ok = type(value) is int and value in _stored_restarts()
        else:
            ok = type(value) is int and fields.VERIFY_RUNS_MIN <= value <= COUNT_MAX
        out[name] = value if ok else None
    return out


def nearest(value: int, choices: Iterable[int]) -> int:
    """``value`` when it is one of ``choices``, else the closest of them (the lower one on a tie)."""
    choices = sorted(choices)
    return value if value in choices or not choices else min(choices, key=lambda c: (abs(c - value), c))


def merged(mine: dict, restarts: Optional[Iterable[int]] = None) -> dict:
    """The values a user's own ones (``own``) come to: each null one is the system's. With ``restarts`` (the user's
    repeat choices) a restart outside them comes to the nearest one."""
    out = {name: SYSTEM[name] if mine.get(name) is None else mine[name] for name in NAMES}
    out.update({name: EXHAUSTED_SYSTEM[name] if mine.get(name) is None else mine[name] for name in EXHAUSTED})
    if restarts is not None:
        out[RESTART] = nearest(out[RESTART], restarts)
    return out


def effective(user_id: Optional[str]) -> dict:
    return merged(own(user_id), restart_choices(user_id))


def shown(user_id: Optional[str]) -> dict:
    """A card's ``default`` for its viewer: their own values, else the system's (a restart is not moved to a choice)."""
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
    """The four time defaults a card of the Flow runs with when it has no time of its own: the runner's, else the
    system's. No count is read (a card with no count runs with the system's)."""
    user_id = runner(flow_id)
    try:
        saved = _repo().get(user_id, _repo().TIME_COLUMNS) if user_id else {}
    except Exception:  # noqa: BLE001 - no store / no table yet: the system defaults
        saved = {}
    return {name: SYSTEM[name] if value is None else value for name, value in _checked(saved, RANGES).items()}


def system_review_count(user_id: Optional[str]) -> int:
    """The review count with no own value: the common row of the creator's role group (``card_init.copy_review_count``
    reads the same group), else 0 (no group, it cannot be read, or a count outside the user's repeat choices)."""
    from flowgate.ai.groups.repository import ai_group_role_profiles as profiles  # noqa: PLC0415
    from flowgate.ai.roles import role_reads  # noqa: PLC0415

    try:
        group = role_reads.creation_role_group(user_id)
        if not group:
            return 0
        rows = profiles.list_profiles(group["ai_group_id"])
        choices = role_reads.card_review_count_choices(user_id)
    except Exception:  # noqa: BLE001 - shown as no group
        return 0
    common = next((row for row in rows if row["type_key"] == profiles.COMMON), None)
    return profiles.effective_review_count(None, common, choices)[0]


def payload(user_id: Optional[str]) -> dict:
    # one read: ``effective`` comes from these very ``values``, never from a second read a PATCH may have changed
    mine, restarts = own(user_id), restart_choices(user_id)
    system = {**SYSTEM, REVIEW: system_review_count(user_id), REVIEW_TEST: fields.DEFAULT_TEST_REVIEW_COUNT,
              **EXHAUSTED_SYSTEM}
    reviews = {name: nearest(system[name] if mine[name] is None else mine[name], restarts) for name in REVIEWS}
    return {"values": mine, "system": system, "effective": {**merged(mine, restarts), **reviews},
            "ranges": {name: list(RANGES[name]) for name in RANGES},
            "choices": {**{name: list(fields.VERIFY_RUN_CHOICES) for name in RUN_COUNTS}, RESTART: list(restarts),
                        **{name: list(restarts) for name in REVIEWS},
                        **{name: list(EXHAUSTED_CHOICES[name]) for name in EXHAUSTED}}}


def patch(user_id: str, body: Any) -> dict:
    """Only the given fields; null clears one. Nothing is saved on a 422: not an integer (a review exhaustion choice:
    not a string), or a time out of its range, a count outside 1..``COUNT_MAX``, a restart / review count outside the
    user's repeat choices or a review exhaustion value other than continue / stop (``not_a_choice``)."""
    if not isinstance(body, dict):
        raise InvalidDefault([{"field": "body", "reason": "not_an_object"}])
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - set(EDITABLE))]
    errors += [{"field": key, "reason": "not_an_integer"} for key in EDITABLE
               if key not in EXHAUSTED and body.get(key) is not None and type(body[key]) is not int]
    errors += [{"field": key, "reason": "not_a_string"} for key in EXHAUSTED
               if body.get(key) is not None and not isinstance(body[key], str)]
    errors += [{"field": key, "reason": "not_a_choice"} for key in EXHAUSTED
               if isinstance(body.get(key), str) and body[key] not in EXHAUSTED_CHOICES[key]]
    if not errors:
        repeats = (RESTART,) + REVIEWS
        restarts = restart_choices(user_id) if any(body.get(k) is not None for k in repeats) else ()
        errors += [{"field": key, "reason": "not_a_choice"} for key in EDITABLE if body.get(key) is not None and (
            (key in RANGES and not RANGES[key][0] <= body[key] <= RANGES[key][1])
            or (key in RUN_COUNTS and not fields.VERIFY_RUNS_MIN <= body[key] <= COUNT_MAX)
            or (key in repeats and body[key] not in restarts))]
    if errors:
        raise InvalidDefault(errors)
    _repo().patch(user_id, {name: body[name] for name in EDITABLE if name in body})
    return {**payload(user_id), "clamped": False}
