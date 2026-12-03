"""A card's verification limits (1-A). Self-check (1-C) and the card document (1-D) read them only through here.

``resolve_verify_limits(flow_id, node_key) -> VerifyLimits(max_runs, run_timeout_sec)``:
- a run card's ``verify_max_runs`` (1 or more) and ``verify_run_sec`` (60..1800);
- unset or invalid: 10 runs, and the runner's own default time, else 300 seconds (``run_defaults``);
- never above ``RUN_TIMEOUT_CEILING_SEC`` (1800, the self-check run's own ceiling);
- any other card (TS, gate, ...) or a card the Flow does not have: the system defaults, whatever a row says.
Old system-settings rows are not read.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from flowgate.flow.card.settings import fields, repository, run_defaults

RUN_TIMEOUT_CEILING_SEC = 1800


@dataclass(frozen=True)
class VerifyLimits:
    max_runs: int
    run_timeout_sec: int


def _whole(value: object, low: int, high: Optional[int] = None) -> Optional[int]:
    """``value`` when it is a whole number of ``low`` or more (and ``high`` or less when there is a ``high``), else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < low or (high is not None and value > high):
        return None
    return value


def default_limits() -> VerifyLimits:
    """The system card defaults alone: 10 runs, 300 seconds."""
    return VerifyLimits(max_runs=fields.DEFAULT_VERIFY_MAX_RUNS,
                        run_timeout_sec=min(fields.DEFAULT_VERIFY_RUN_SEC, RUN_TIMEOUT_CEILING_SEC))


def resolve_verify_limits(flow_id: str, node_key: str) -> VerifyLimits:
    """The card's ``(max_runs, run_timeout_sec)``: its own values, else the card defaults (see the module head)."""
    default = default_limits()
    node = repository.card_node(flow_id, node_key)
    if node is None or fields.card_kind(node.get("node_type"), node.get("doc_type")) != fields.RUN:
        return default
    seconds = run_defaults.for_flow(flow_id)["verify_run_sec"]
    default = VerifyLimits(max_runs=default.max_runs, run_timeout_sec=min(seconds, RUN_TIMEOUT_CEILING_SEC))
    stored = repository.values(flow_id, node_key)
    runs = _whole(stored.get(fields.VERIFY_MAX_RUNS.name), fields.VERIFY_RUNS_MIN)
    seconds = fields.seconds_value(stored, "verify_run_sec", default.run_timeout_sec)
    return VerifyLimits(
        max_runs=default.max_runs if runs is None else runs,
        run_timeout_sec=min(seconds, RUN_TIMEOUT_CEILING_SEC))
