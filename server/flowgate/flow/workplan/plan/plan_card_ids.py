"""Card identity of work plan steps: new ids and assignment against the previous body."""
from __future__ import annotations

import secrets
from typing import Any, Iterable, Optional

from flowgate.flow.workplan.plan import card_stages
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_PAIR_MAP,
)
from flowgate.flow.workplan.plan.plan_errors import WorkPlanValidationError, _error
from flowgate.flow.workplan.plan.plan_types import expand_steps, legacy_card_id


_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def new_card_id(taken: Iterable[str] = ()) -> str:
    """A server-assigned card id that was never used before.

    ``c_`` + 12 base36 digits of randomness: never the ``<TYPE>#<n>`` shape a legacy id has,
    and never the reserved ``retired:`` prefix, so a re-added card can never collide with a
    deleted card's key-shaped legacy id.
    """
    taken_set = set(taken)
    while True:
        number = secrets.randbits(62)
        digits = []
        for _ in range(12):
            number, rest = divmod(number, 36)
            digits.append(_BASE36[rest])
        value = "c_" + "".join(digits)
        if value not in taken_set:
            return value


def card_type_of_step(step: dict) -> Optional[str]:
    """The type that names a card: the instruction (or single) step's type."""
    code = step.get("type")
    if card_stages.is_instruction(step):
        return card_stages.card_type(step)
    if step.get("pair_role") == "result":
        for instruction, result in WORK_PLAN_PAIR_MAP.items():
            if result == code:
                return instruction
    return code


def _fixed_order_keys(body: dict, project_id: Optional[str]) -> Optional[list[str]]:
    try:
        return [
            step["key"]
            for step in expand_steps(
                body.get("counted_types") or [], body.get("quantities") or {}, project_id,
            )
        ]
    except Exception:  # noqa: BLE001 — a malformed body is validate()'s to report
        return None


def assign_card_ids(
    body: Any,
    previous: Optional[dict],
    *,
    project_id: Optional[str] = None,
    action: str = "save",
) -> Any:
    """Apply the card-id save contract against the body being replaced.

    validate() only sees one body, so the rules that need the previous one live here and
    run before it, on every save path (PUT work-plan, inbox WP new/edit):

    * a sent ``card_id`` must exist in the previous body (``card_id_unknown``) and keep its
      card type (``card_id_type_changed``) — a client cannot invent an id or revive a
      deleted card's id and so get linked to that card's sequence rows;
    * a step without ``card_id`` is a new card only if its key is new; the server gives it a
      fresh id. A step whose key existed but which lost its id is refused
      (``card_id_missing``) — after renumbering, the old key may belong to another card.
      the one exception is a key reused by renumbering while every previous card
      of that card type is still sent with its id — then no previous card can be the one
      that lost its id, so the step is a new card (the editor moved a new card ahead of an
      existing one of the same type);
    * a body with no card_id at all whose steps are in the fixed expand_steps() order (an
      old import or an old AI answer) inherits the ids of the same keys.

    With no previous body (creation), sent ids are kept and missing ones are assigned.
    Revision restore deliberately does not come through here: it brings back a snapshot's
    own ids. A malformed body is returned untouched for validate() to report.
    """
    if not isinstance(body, dict) or not isinstance(body.get("steps"), list):
        return body
    if (previous or {}).get("card_stage_model") == card_stages.MODEL:
        body = card_stages.upgrade(body)
    steps = body["steps"]
    if any(not isinstance(step, dict) for step in steps):
        return body
    sent_any = any(step.get("card_id") is not None for step in steps)
    prev_steps = (
        [step for step in previous.get("steps") or [] if isinstance(step, dict)]
        if isinstance(previous, dict) else None
    )
    if prev_steps is None and not sent_any:
        return body  # creation of a legacy-shaped body: validate() fills card_id = key

    prev_card_types: dict[str, Optional[str]] = {}
    prev_card_by_key: dict[str, str] = {}
    prev_ids_by_type: dict[Optional[str], set] = {}
    prev_keys: set = set()
    for step in prev_steps or []:
        prev_keys.add(step.get("key"))
        card_id = step.get("card_id")
        if card_id is None or step.get("pair_role") == "result":
            continue
        prev_card_types[card_id] = card_type_of_step(step)
        prev_card_by_key[step.get("key")] = card_id
        prev_ids_by_type.setdefault(card_type_of_step(step), set()).add(card_id)

    out = [dict(step) for step in steps]
    taken = set(prev_card_types) | {
        step["card_id"] for step in out if isinstance(step.get("card_id"), str)
    }
    errors: list[dict] = []

    if prev_steps is not None and not sent_any:
        fixed = _fixed_order_keys(body, project_id)
        if fixed is None or [step.get("key") for step in out] != fixed:
            for index, step in enumerate(out):
                if step.get("key") in prev_keys:
                    errors.append(_error(
                        "card_id_missing", f"steps[{index}].card_id", step.get("key"),
                    ))
            if errors:
                raise WorkPlanValidationError(errors, action=action)
        inherited: dict[str, str] = {}
        for step in out:
            card_key = legacy_card_id(step.get("key"), step.get("pair_key"), step.get("pair_role"))
            if card_key not in inherited:
                card_id = prev_card_by_key.get(card_key)
                if card_id is None or prev_card_types.get(card_id) != card_type_of_step(step):
                    card_id = new_card_id(taken)
                    taken.add(card_id)
                inherited[card_key] = card_id
            step["card_id"] = inherited[card_key]
        return {**body, "steps": out}

    if prev_steps is not None:
        for index, step in enumerate(out):
            card_id = step.get("card_id")
            if card_id is None:
                continue
            if card_id not in prev_card_types:
                errors.append(_error(
                    "card_id_unknown", f"steps[{index}].card_id", step.get("key"), value=card_id,
                ))
            elif prev_card_types[card_id] != card_type_of_step(step):
                errors.append(_error(
                    "card_id_type_changed", f"steps[{index}].card_id", step.get("key"),
                    value=card_id,
                ))

    sent_ids = {step["card_id"] for step in out if isinstance(step.get("card_id"), str)}

    def _lost_previous_id(step: dict) -> bool:
        # A reused key is a lost id unless every previous card of this card type is accounted
        # for by id in the sent body (a new card renumbered onto an old key).
        if step.get("key") not in prev_keys:
            return False
        return not prev_ids_by_type.get(card_type_of_step(step), set()) <= sent_ids

    # Instruction/single steps first, so a new result step can take its own instruction's id.
    for index, step in enumerate(out):
        if step.get("card_id") is not None or step.get("pair_role") == "result":
            continue
        if _lost_previous_id(step):
            errors.append(_error("card_id_missing", f"steps[{index}].card_id", step.get("key")))
            continue
        step["card_id"] = new_card_id(taken)
        taken.add(step["card_id"])
    by_key = {step.get("key"): step for step in out}
    for index, step in enumerate(out):
        if step.get("card_id") is not None or step.get("pair_role") != "result":
            continue
        if _lost_previous_id(step):
            errors.append(_error("card_id_missing", f"steps[{index}].card_id", step.get("key")))
            continue
        partner = by_key.get(step.get("pair_key"))
        if partner is not None and partner.get("card_id") is not None:
            step["card_id"] = partner["card_id"]
        else:
            step["card_id"] = new_card_id(taken)
            taken.add(step["card_id"])
    if errors:
        raise WorkPlanValidationError(errors, action=action)
    return {**body, "steps": out}
