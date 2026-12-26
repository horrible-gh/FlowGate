"""Whether the chat AI may delete a card: the one rule for the context read (``context.py``) and
the chat's card delete (``interaction.chat.control.delete_tools``).

``judge`` is pure: each caller reads the facts its own way (the context from its read snapshot, the delete inside its
Flow guard) and hands them over, so both answer the same ``deletable`` and the same reasons for the same card.
``progress_history`` is the one read of the card's earlier progress, shared by both.

- Deletable: a card that never went forward in ANY run of the Flow (no node run, or ``pending``, and no earlier node
  run, attempt or state-change event), not held, whose instruction / brief / scenario / report / plan lines hold no
  written body, and not a start card (R / B).
- Refused (``chat_card_started``, the 409 of the delete) with every reason found:
  - ``requirement_card``: a start card (R / B, or the card bound to the Flow's root);
  - ``subflow_card``: the start or end card inside a subflow (they go with it);
  - ``node_status:<status>``: the current run's node run is past ``pending`` (open, review, done, rejected, ...);
  - ``earlier_node_status:<status>`` / ``attempt_history:<status>`` / ``event_history:<status>``: it went forward
    once and was put back to pending (a Stop, a cancelled discard, a take-back: ``progress_history``);
  - ``held``: paused;
  - ``<slot>_has_body``: a written line;
  - ``discarded_after_start``: a discarded card that had started.
- A subflow card goes with every card inside (``judge_subflow``): refused with the reasons of each card inside that may
  not be deleted. Its arrows never refuse it, the delete leads them on. Only the cards inside are judged here: the
  delete itself also refuses a Flow that runs or is paused (409 ``graph_run_locked``) and a subflow whose start or end
  card is protected or whose next card has started (409 ``subflow_card_started``), and ``deletable`` may be true then.
- Refused for its arrows (``chat_card_delete_ambiguous``, the delete's other 409), only when nothing above refuses it:
  ``several_before_and_after`` -- several cards before it and several after it (``neighbours`` of the definition the
  delete changes), with the pairs to join first as ``candidates``.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional

import sqlalchemy as sa

from flowgate.flow.card.documents import slots as cs
from flowgate.flow.graph.model.graph_model import SUBFLOW_NODE_TYPES
from flowgate.flow.graph.store import run_store
from flowgate.infra.db import tables

REFUSAL_CODE = "chat_card_started"          # the HTTP code the delete answers (409) for every refusal below
AMBIGUOUS_CODE = "chat_card_delete_ambiguous"   # the delete's 409 when the arrows around the card cannot be joined
REASON_LINKS = "several_before_and_after"
ROOT_DOC_TYPES = frozenset({"R", "B"})
NEVER_STARTED = frozenset({"pending"})
BODY_SLOTS = (cs.INSTRUCTION, cs.BRIEF, cs.SCENARIO, cs.REPORT, cs.PLAN)

REASON_REQUIREMENT = "requirement_card"
REASON_SUBFLOW = "subflow_card"
REASON_HELD = "held"
REASON_DISCARDED_STARTED = "discarded_after_start"

_r = tables.graph_runs.c
_n = tables.graph_node_runs.c
_a = tables.graph_node_attempts.c
_e = tables.graph_run_events.c


def _history(flow_id: str, node_key: Optional[str]) -> tuple:
    """``(reason, statement)`` of the three reads of ``progress_history``: one row per card."""
    node_runs = (
        sa.select(_n.node_key, sa.func.min(_n.status).label("status"))
        .select_from(tables.graph_node_runs).join(tables.graph_runs, _r.run_id == _n.run_id)
        .where(_r.group_id == flow_id, _n.status != "pending").group_by(_n.node_key))
    attempts = (
        sa.select(_a.node_key, sa.func.min(_a.status).label("status"))
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id).group_by(_a.node_key))
    events = (
        sa.select(_e.node_key, sa.func.min(_e.to_status).label("status"))
        .select_from(tables.graph_run_events).join(tables.graph_runs, _r.run_id == _e.run_id)
        .where(_r.group_id == flow_id, _e.node_key.is_not(None),
               sa.or_(_e.to_status != "pending", sa.func.coalesce(_e.from_status, "pending") != "pending"))
        .group_by(_e.node_key))
    if node_key is not None:
        node_runs = node_runs.where(_n.node_key == node_key)
        attempts = attempts.where(_a.node_key == node_key)
        events = events.where(_e.node_key == node_key)
    return ("earlier_node_status", node_runs), ("attempt_history", attempts), ("event_history", events)


def progress_history(flow_id: str, node_key: Optional[str] = None) -> dict[str, list[str]]:
    """``{node_key: [reason]}`` of the cards that went forward in ANY run of the Flow, not only the current one (one
    card with ``node_key``; absent: never). The current node run says ``pending`` after a Stop, a Time Machine take-back
    or a cancelled discard (``release.release``) although the card was opened, worked on and had its attempt
    invalidated: its attempts, its earlier runs' node runs and its state-change events stay. A discard's own event
    (pending -> pending) is no progress. Three reads for the whole Flow."""
    if not run_store.available():
        return {}
    out: dict[str, list[str]] = {}
    for reason, statement in _history(flow_id, node_key):
        for row in run_store._all(statement):
            out.setdefault(row["node_key"], []).append(f"{reason}:{row.get('status')}")
    return out


def neighbours(edges: Iterable[dict], node_key: str) -> tuple[list[str], list[str]]:
    """``(before, after)``: the cards with an arrow into / out of the card, each once, in arrow order."""
    edges = list(edges)
    return (list(dict.fromkeys(e["source"] for e in edges if e["target"] == node_key)),
            list(dict.fromkeys(e["target"] for e in edges if e["source"] == node_key)))


def links_ambiguous(before: list, after: list) -> bool:
    """Several cards on both sides: which previous card goes on to which next card is not known."""
    return len(before) > 1 and len(after) > 1


def judge(*, doc_type: Optional[str], root_bound: bool = False, status: Optional[str] = None, held: bool = False,
          discarded: bool = False, history: Iterable[str] = (), written_slots: Iterable[str] = (),
          before: Iterable[str] = (), after: Iterable[str] = (), node_type: Optional[str] = None) -> dict:
    """``{"deletable": bool, "refusal_code": str | None, "reasons": [str], "candidates": [{source, target}]}``.

    ``status``: the current run's node run status (None: no node run); ``history``: this card's
    ``progress_history`` reasons; ``written_slots``: the card's lines whose document has a written body (only
    ``BODY_SLOTS`` count); ``before`` / ``after``: its ``neighbours`` (left empty: its arrows are not judged)."""
    reasons: list[str] = []
    if root_bound or str(doc_type or "").strip().upper() in ROOT_DOC_TYPES:
        reasons.append(REASON_REQUIREMENT)
    if node_type in SUBFLOW_NODE_TYPES:
        reasons.append(REASON_SUBFLOW)
    started = status is not None and status not in NEVER_STARTED
    if started:
        reasons.append(f"node_status:{status}")
    history = [r for r in history if r not in reasons]
    reasons += history
    if held:
        reasons.append(REASON_HELD)
    reasons += [f"{slot}_has_body" for slot in dict.fromkeys(written_slots) if slot in BODY_SLOTS]
    if discarded and (started or history):
        reasons.append(REASON_DISCARDED_STARTED)
    if reasons:
        return {"deletable": False, "refusal_code": REFUSAL_CODE, "reasons": reasons, "candidates": []}
    before, after = list(before), list(after)
    if links_ambiguous(before, after):
        return {"deletable": False, "refusal_code": AMBIGUOUS_CODE, "reasons": [REASON_LINKS],
                "candidates": [{"source": p, "target": s} for p in before for s in after]}
    return {"deletable": True, "refusal_code": None, "reasons": [], "candidates": []}


def judge_subflow(inside: Mapping[str, Iterable[str]]) -> dict:
    """``judge``'s answer for a subflow card, with ``cards``: the cards inside that refuse it. ``inside``: ``{node_key:
    the reasons judge found}`` of the cards inside, without the start and end card."""
    cards = [{"node_key": key, "reasons": list(reasons)} for key, reasons in inside.items() if reasons]
    return {"deletable": not cards, "refusal_code": REFUSAL_CODE if cards else None,
            "reasons": sorted({reason for card in cards for reason in card["reasons"]}), "candidates": [],
            "cards": cards}
