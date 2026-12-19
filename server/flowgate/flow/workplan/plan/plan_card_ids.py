"""Card identity of work plan steps: new ids and the type that names a card."""
from __future__ import annotations

import secrets
from typing import Iterable, Optional

from flowgate.flow.workplan.plan import card_stages
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_PAIR_MAP,
)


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
