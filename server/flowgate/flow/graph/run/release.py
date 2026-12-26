"""Put a started, unfinished card back to pending without the Time Machine.

A card that is open or in review and that nothing works on can go back to pending the way a Stop puts it back
(``stop.invalidate_attempt`` + ``stop.reset_node``): its active attempt is invalidated with its tokens, the node run is
reset, and the next step / full command opens it with a new attempt. Its documents stay the card's history. Nothing of
Git is touched — an unfinished card has no merge on the Flow's branch — so no Time Machine operation is needed (the
Time Machine itself takes back done cards only, ``impact.calculate`` ``node_not_done``).

Two callers:

- ``discard.change`` (Undo discard): the card whose discard is cancelled, and the unfinished cards below it that started
  while it was discarded, go back to pending. A discard ends the card's AI work but leaves its node run open / in
  review; without this a cancelled discard left a card that looked started, with nobody working on it, closing its
  anchors (``editing.protect_placement``) and its own definition (``editing.protect_definition``).
- ``revision`` (the run's adoption of a new definition, and the draft confirmation before it): when the only thing
  refusing the definition is such a card (``graph_node_protected`` / ``graph_anchor_closed``), the card is put back and
  the run goes on, instead of the command being refused.

Never released (``releasable``): a done or rejected card, a confirm card (gate) or join card, a root-bound card, a card
with a requested / running execution or an AI still working, a card whose result is being merged or already merged, and
any card while a Time Machine operation is unfinished. Those refuse as before.

Lock order: the Flow's Stop gate exclusively (``fence``), then the Flow guard — as every attempt replacement.
"""
from __future__ import annotations

import contextlib
import logging
from typing import Iterable

import sqlalchemy as sa

from flowgate.flow.graph.store import definition_store, run_store
from flowgate.infra.db import tables

log = logging.getLogger(__name__)

STATUSES = frozenset({"open", "review"})
IDLE_ONLY = frozenset({"idle"})
UNLOCKED = frozenset({"idle", "running", "paused"})
REASON_DISCARD = "discard_cancelled"
REASON_DEFINITION = "definition_changed"

_a = tables.graph_node_attempts.c
_e = tables.graph_attempt_runs.c


@contextlib.contextmanager
def fence(flow_id: str):
    """The Flow's Stop gate, exclusively, before the Flow guard. Yields whether it is held: a thread inside a shared
    hold of the Flow, or a gate that stays busy, yields False (nothing is released then)."""
    from flowgate.flow.graph.run.execution import fencing
    if fencing.exclusive_held(flow_id):
        yield True
        return
    if fencing._held().get(flow_id):
        yield False
        return
    gate = fencing.exclusive(flow_id)
    try:
        gate.__enter__()
    except fencing.FlowLockTimeout:
        log.warning("card release took no fence flow=%s: the Stop gate stayed busy", flow_id)
        yield False
        return
    try:
        yield True
    finally:
        gate.__exit__(None, None, None)


def _merged(attempt: dict) -> bool:
    commit = attempt.get("integrated_commit")
    return bool(commit) and commit not in (attempt.get("result_commit"), attempt.get("input_commit"))


def releasable(flow_id: str, run, *, run_statuses=IDLE_ONLY) -> frozenset:
    """The run's cards that may go back to pending now (read only)."""
    if not run or run.get("status") not in run_statuses:
        return frozenset()
    from flowgate.flow.graph.time_machine.operation import busy
    if busy(flow_id):
        return frozenset()
    run_id = run["run_id"]
    record = definition_store.revision(flow_id, int(run["revision_no"])) or {"nodes": []}
    cards = {n["node_key"] for n in record["nodes"] if n.get("node_type") == "document"}
    keys = {r["node_key"] for r in run_store.node_runs(run_id)
            if r["status"] in STATUSES and not int(r.get("root_bound") or 0) and r["node_key"] in cards}
    if not keys:
        return frozenset()
    keys -= {r["node_key"] for r in run_store._all(
        sa.select(_a.node_key).select_from(tables.graph_attempt_runs)
        .join(tables.graph_node_attempts, _a.attempt_id == _e.attempt_id)
        .where(_e.run_id == run_id, _e.status.in_(["requested", "running"])).distinct())}
    for attempt in run_store._all(
            sa.select(tables.graph_node_attempts).where(_a.run_id == run_id, _a.status == "active")):
        if (attempt.get("integration_status") or "none") != "none" or _merged(attempt):
            keys.discard(attempt["node_key"])
    if keys:
        from flowgate.flow.graph.ports import card_settings_ports
        keys = {k for k in keys if not card_settings_ports.ai_working(flow_id, k, None)}
    return frozenset(keys)


def downstream(flow_id: str, run: dict, node_key: str) -> set:
    """The cards below ``node_key`` in the run's own revision (never the mutable draft), its subflows expanded."""
    record = definition_store.run_revision(flow_id, int(run["revision_no"])) or {"nodes": [], "edges": []}
    present = {n["node_key"] for n in record["nodes"]}
    nexts: dict = {}
    for e in record["edges"]:
        if e["source"] in present and e["target"] in present:
            nexts.setdefault(e["source"], set()).add(e["target"])
    seen, todo = {node_key}, [node_key]
    while todo:
        for key in nexts.get(todo.pop(), ()):
            if key not in seen:
                seen.add(key)
                todo.append(key)
    seen.discard(node_key)
    return seen


def release(ctx, keys: Iterable[str], reason: str, *, run_statuses=IDLE_ONLY) -> list[str]:
    """Inside the Flow guard, under the exclusive Stop gate: ``keys`` go back to pending. Judged again here; a key
    that is not releasable any more raises ``ValueError`` (the guard rolls back). Returns the attempts it invalidated
    (their worktrees are removed outside the guard, ``cleanup``)."""
    from flowgate.flow.graph.run import stop
    from flowgate.flow.graph.run.execution import fencing
    wanted = set(keys)
    if not wanted:
        return []
    if not fencing.exclusive_held(ctx.flow_id):
        raise ValueError("not_fenced")
    lost = wanted - releasable(ctx.flow_id, ctx.run, run_statuses=run_statuses)
    if lost:
        raise ValueError("not_releasable: " + ", ".join(sorted(lost)))
    invalidated: list[str] = []
    for row in run_store.node_runs(ctx.run_id):
        key = row["node_key"]
        if key not in wanted:
            continue
        for attempt in run_store._all(
                sa.select(_a.attempt_id)
                .where(_a.run_id == ctx.run_id, _a.node_key == key, _a.status == "active")
                .order_by(_a.created_at, _a.attempt_id)):
            if stop.invalidate_attempt(attempt["attempt_id"], reason):
                invalidated.append(attempt["attempt_id"])
        stop.reset_node(ctx, row, reason)
    for p in run_store.pending_propagations(ctx.run_id):
        if p["node_key"] in wanted:
            run_store.mark_propagation_done(ctx.run_id, int(p["source_event_seq"]))
    log.info("cards put back to pending run=%s reason=%s nodes=%s", ctx.run_id, reason, sorted(wanted))
    return invalidated


def cleanup(attempt_ids) -> None:
    """Outside every guard: the worktrees of the attempts a release invalidated (best effort; a tree left behind goes
    at the next start, as after a Time Machine operation)."""
    from flowgate.flow.graph.run.execution import workspace
    for attempt_id in dict.fromkeys(attempt_ids or ()):
        try:
            workspace.cleanup(attempt_id)
        except Exception:  # noqa: BLE001
            log.warning("card release worktree cleanup failed attempt=%s", attempt_id, exc_info=True)
