"""The card runs of the level 「강」 (high): with a step missing a chat AI starts no work card, unless the cards of
that step run before it in the same command.

A work card is a T or a TS: the AI of a test card may change the source too. Every way a chat AI starts one passes
here before anything is changed: running the Flow or a subflow, running a card again, starting the Flow again, and
discarding or deleting a card of a run that goes on, which opens the cards below it without a run command.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.run import discard, editing, hold
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.interaction.chat.edge import allowance, guard, steps

_log = logging.getLogger(__name__)

WORK_TYPES = ("T", "TS")
_PENDING = "pending"


@dataclass(frozen=True)
class Picture:
    """What a command starts: ``cards`` of the definition with their arrows, the ones it ``starts``, the ones that run
    in it (``runs``), and the discarded ones, which are passed through as if they were not there."""
    record: dict
    starts: frozenset
    runs: frozenset
    discarded: frozenset

    def out_of_order(self, missing: list[str]) -> list[str]:
        """The work cards it starts without a card of every missing step running before them."""
        types = {node["node_key"]: node.get("doc_type") for node in self.record["nodes"]}
        before: dict[str, set] = {}
        for edge in self.record["edges"]:
            before.setdefault(edge["target"], set()).add(edge["source"])
        work = sorted(key for key in self.starts if types.get(key) in WORK_TYPES)
        if steps.REQUIREMENT in missing:
            return work
        out = []
        for key in work:
            ahead = _reach({key}, before) & self.runs - self.discarded
            if not set(missing) <= {steps.CARD_STEP.get(types.get(card)) for card in ahead}:
                out.append(key)
        return out

    @property
    def starts_work(self) -> bool:
        return any(node["node_key"] in self.starts and node.get("doc_type") in WORK_TYPES
                   for node in self.record["nodes"])


def require_start(token: Optional[dict], flow_id: str, record: dict, subflow_key: Optional[str]) -> None:
    """The chat runs the Flow with the definition ``record``, or only the cards inside ``subflow_key``. Every card that
    is not done counts: a run command also goes on with a card that is open or was sent back in review."""
    def picture() -> Picture:
        whole = subflow.expand(record)
        statuses = _statuses(run_store.current_run(flow_id))
        gone, held = discard.discarded(flow_id), hold.held(flow_id)
        runs = frozenset(node["node_key"] for node in whole["nodes"]
                         if (subflow_key is None or node.get("subflow_key") == subflow_key)
                         and statuses.get(node["node_key"]) != "done") - gone - held
        return Picture(whole, runs, runs, gone)
    _require(token, flow_id, picture)


def require_retry(token: Optional[dict], flow_id: str, node_key: str) -> None:
    """The chat runs one card again: no other card runs with it."""
    def picture() -> Picture:
        run = run_store.current_run(flow_id)
        only = frozenset({node_key})
        return Picture(_run_record(flow_id, run), only, only, frozenset())
    _require(token, flow_id, picture)


def require_restart(token: Optional[dict], flow_id: str) -> None:
    """The chat starts the Flow again: a new run of every card."""
    def picture() -> Picture:
        latest = definition_store.latest_revision_no(flow_id)
        record = _expanded(definition_store.run_revision(flow_id, latest) if latest is not None else None)
        gone = discard.discarded(flow_id)
        runs = frozenset(node["node_key"] for node in record["nodes"]) - gone - hold.held(flow_id)
        return Picture(record, runs, runs, gone)
    _require(token, flow_id, picture)


def require_discard(token: Optional[dict], flow_id: str, node_key: str, on: bool = True) -> None:
    """The chat discards (or deletes) a card, or takes its discard back: the cards the running Flow opens because of
    it. Without a run that goes on nothing starts."""
    def picture() -> Picture:
        run = run_store.current_run(flow_id)
        if not run or run["status"] not in editing.DISCARD_DELETE:
            return Picture({"nodes": [], "edges": []}, frozenset(), frozenset(), frozenset())
        record = _run_record(flow_id, run)
        drawn = definition_store.revision(flow_id, run["revision_no"]) or {}
        frame = subflow.frames(drawn.get("nodes") or []).get(node_key)
        changed = frozenset({node_key, *(frame.members if frame else ())})
        gone = discard.discarded(flow_id)
        gone = gone | changed if on else gone - changed
        statuses = _statuses(run)
        runs = frozenset(node["node_key"] for node in record["nodes"]
                         if statuses.get(node["node_key"]) != "done" and _in_command(run, node)) - gone \
            - hold.held(flow_id)
        after: dict[str, set] = {}
        for edge in record["edges"]:
            after.setdefault(edge["source"], set()).add(edge["target"])
        opened = _reach(changed, after) if on else changed
        starts = frozenset(key for key in runs & opened if statuses.get(key, _PENDING) == _PENDING or not on)
        return Picture(record, starts, runs, gone)
    _require(token, flow_id, picture)


def _require(token: Optional[dict], flow_id: str, picture: Callable[[], Picture]) -> None:
    """Refuse the command of a chat of the level high (409 with ``missing_steps`` and ``node_keys``), or let it pass."""
    call = guard.high_call(token)
    if call is None:
        return
    code, missing, out = None, [], []
    try:
        shown = picture()
        if not shown.starts_work:
            return
        code, missing = guard.judge(flow_id)
        if code is None:
            return
        out = shown.out_of_order(missing) if missing else shown.out_of_order([steps.REQUIREMENT])
        if not out:
            return
    except Exception:  # noqa: BLE001 -- what cannot be judged is refused, never let through
        _log.warning("the cards a chat of flow %s starts could not be judged", flow_id, exc_info=True)
        code, missing = guard.CHECK_FAILED, []
    if call["allowance_id"]:
        allowance.use_of(call)
        return
    refusal = guard.refused(call, guard.CARD_RUN, code, missing)
    raise GraphApiError(refusal["status"], refusal["code"],
                        {"flow_id": flow_id, "missing_steps": refusal["missing_steps"], "node_keys": out},
                        message=refusal["message"])


def _run_record(flow_id: str, run: Optional[dict]) -> dict:
    return _expanded(definition_store.run_revision(flow_id, run["revision_no"]) if run else None)


def _expanded(record: Optional[dict]) -> dict:
    return record if record is not None else {"nodes": [], "edges": []}


def _statuses(run: Optional[dict]) -> dict[str, str]:
    return {row["node_key"]: row["status"] for row in run_store.node_runs(run["run_id"])} if run else {}


def _in_command(run: dict, node: dict) -> bool:
    """The card is one the run's command opens."""
    if run.get("command_subflow") is not None and node.get("subflow_key") != run["command_subflow"]:
        return False
    return run.get("run_mode") != "step" or node["node_key"] in (run.get("step_node_keys") or ())


def _reach(start, nexts: dict[str, set]) -> set:
    """Every card reached from ``start`` along ``nexts``, without the start itself unless a card leads back to it."""
    seen: set = set()
    stack = [card for key in start for card in nexts.get(key, ())]
    while stack:
        key = stack.pop()
        if key not in seen:
            seen.add(key)
            stack.extend(nexts.get(key, ()))
    return seen
