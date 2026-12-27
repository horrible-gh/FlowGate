"""Card discard (Discard card) — a person closes a card nobody needs any more.

A discarded card is a card setting (``graph_node_settings`` field ``discarded`` = true, an optional
``discard_reason`` text), kept by node key like the Hold, so it survives revisions and an idle run. Nothing of the card
is removed: its node, its node run, its documents (instruction, report) and their history stay as they are. Only a
person's "Undo discard" clears it again.

- Never opened: the Flow's discarded node keys join the Hold's in ``graph_execution_hooks`` ``held_nodes``
  (``not_openable``), so every opening, dispatch, restart and review start that skips a held card skips a discarded
  one too. The card's own ``hold`` flag on the wire stays the Hold's (``held``) — a discarded card is not shown held.
- Never waited for: the resolver reads them as ``RunState.discarded`` (``discarded_nodes``). The cards below a discarded
  card do not wait for it but for the cards before it: it counts as finished for its successors once every card before
  it that is not discarded is done (``frontier.waited_for``, read by ``run_candidates`` / ``in_edge_states``; at once
  when nothing is before it), and the approval of the last of them opens what is below it (``frontier.next_cards``). A
  discarded run target counts as finished for the completion policy whatever is before it, so the Flow does not wait for
  it. Its rows are left out of the idle reason (a discarded card in review / rejected / waiting for a person blocks
  nothing).
- Never holds back the archive or the end cleanup: its attempt stays active (only done / gate_rejected end one), but
  ``cleanup.activity_blocker`` leaves a discarded card's active attempt out of ``work_unfinished``. A cancelled discard
  counts it again.
- Allowed while the card runs or waits for review: ``discard`` asks every live AI execution of the card's active
  attempt to end (``requested`` -> ``cancelled``, ``running`` -> ``cancel_requested_at``, then the existing process kill
  outside the guard) and settles the run again in the same guard (``settle.settle_run``): a running run opens what the
  card was blocking, an idle run judges its reason again (``completed`` when it was the last one). The work of the
  opened cards starts after the commit (``jobs``); nothing starts when the discard is rolled back.
- A command card's commands that a run started end the same way: asked to end in the discard's transaction (a waiting
  one never starts, ``ask_cancel_card_commands``), their processes after it. The command run ends ``interrupted``. The
  commands a person started on the card go on.
- F146, Undo discard puts the card back: a discard ended the card's AI work but left its node run open / in review, so
  a cancelled discard used to leave a card that looked started with nobody working on it — closing its anchors and its
  own definition (``editing``) and refusing the run. Now the cancel puts that card back to pending (``release``: its
  attempt invalidated as a Stop does, its documents kept as history), together with the unfinished cards below it that
  started while it was discarded; the run opens them again in their turn. Done cards below it are left as they are, and
  a card something still works on (a live execution, a merge) keeps its state. Lock order: the Flow's Stop gate
  exclusively (``release.fence``), then the Flow guard.
- A subflow card stands for the cards inside it. Only the subflow card keeps the setting; the cards inside inherit it
  when they are read (``_inherited``), the start and end card too. A card that was discarded on its own keeps its own
  setting, so taking the subflow's discard back never brings it back. A card inside that is done stays done.
- Refused: a disposed Flow (``require_writable``), an unfinished Time Machine operation, a stopping run (409
  ``graph_run_locked``, the Stop is ending the run's work), a card done in the Flow's run (409
  ``graph_discard_done_node``: a done card is taken back with Rewind, not discarded; a subflow is done with its end
  card), an unknown card (404). A start or end card alone (422 ``subflow_card_not_discardable``), a card inside a
  discarded subflow (409 ``subflow_discarded``), a subflow whose end card is merging (409 ``subflow_merging``).
- Every change is a ``graph_canvas_changed`` (reason ``discard``) and, when the Flow's run has the node, a
  ``graph_node_state_changed`` with its status unchanged (cause ``discarded`` / ``discard_cancelled``).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.flow.card.settings import repository
from flowgate.flow.graph.model.graph_model import SUBFLOW_END_NODE_TYPE, SUBFLOW_FRAME_TYPES
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run import hold
from flowgate.flow.graph.run import run_state as engine
from flowgate.flow.graph.store import definition_store, subflow_store
from flowgate.infra.db import tables

log = logging.getLogger(__name__)

FIELD = "discarded"
REASON_FIELD = "discard_reason"
REASON_MAX = 500
DONE_NODE = "graph_discard_done_node"
FRAME_CARD, SUBFLOW_DISCARDED, SUBFLOW_MERGING = "subflow_card_not_discardable", "subflow_discarded", "subflow_merging"
CAUSE_DISCARDED, CAUSE_CANCELLED = "discarded", "discard_cancelled"
CANVAS_REASON = "discard"
_STOPPING = "stopping"

_a = tables.graph_node_attempts.c
_e = tables.graph_attempt_runs.c


def discarded(flow_id: str) -> frozenset:
    """The Flow's discarded node keys (``graph_execution_hooks`` ``discarded_nodes``), the cards inside a discarded
    subflow included."""
    stored = repository.keys_with(flow_id, FIELD, True)
    return stored | _inherited(flow_id, stored) if stored else stored


def _memberships(flow_id: str) -> tuple[dict, ...]:
    """``{node_key: subflow_key}`` of the draft and of the revision the Flow's run is on (the latest without a run): a
    card that only one of the two has inside a subflow counts as inside it until they agree."""
    if not subflow_store.available():
        return ()
    run = engine.active_run(flow_id)
    number = run["revision_no"] if run else definition_store.latest_revision_no(flow_id)
    return (subflow_store.draft_members(flow_id),
            subflow_store.revision_members(flow_id, int(number)) if number is not None else {})


def _inherited(flow_id: str, stored: frozenset) -> frozenset:
    """The cards inside the subflow cards of ``stored`` that are not done in the Flow's run."""
    inside = {key for members in _memberships(flow_id) for key, owner in members.items() if owner in stored}
    run = engine.active_run(flow_id) if inside else None
    if run:
        inside -= {r["node_key"] for r in engine.node_runs(run["run_id"]) if r["status"] == "done"}
    return frozenset(inside)


def not_openable(flow_id: str) -> frozenset:
    """Held or discarded: never opened by a run (``graph_execution_hooks`` ``held_nodes``)."""
    return frozenset(hold.held(flow_id)) | discarded(flow_id)


def state_of(flow_id: str, node_key: str) -> dict:
    """``{"discarded": bool, "discard_reason": str | None}`` of one card."""
    stored = repository.values(flow_id, node_key)
    on = stored.get(FIELD) is True
    reason = stored.get(REASON_FIELD) if on else None
    return {"discarded": on, "discard_reason": reason if isinstance(reason, str) and reason else None}


def clean_reason(reason: Any) -> Optional[str]:
    """The optional reason as stored: trimmed text up to ``REASON_MAX`` characters, None when empty. Raises
    ``ValueError("not_a_text")`` for anything that is not text."""
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise ValueError("not_a_text")
    text = reason.strip()
    return text[:REASON_MAX] if text else None


def _node_type(flow_id: str, node_key: str) -> Optional[str]:
    return (repository.card_node(flow_id, node_key) or {}).get("node_type")


def _require_own_discard(flow_id: str, node_key: str, memberships: tuple) -> None:
    """A card inside a subflow has a discard of its own: it is no start or end card, and its subflow is not discarded."""
    owners = {members[node_key] for members in memberships if node_key in members}
    if not owners:
        return
    params = {"flow_id": flow_id, "node_key": node_key, "subflow_key": min(owners)}
    if _node_type(flow_id, node_key) in SUBFLOW_FRAME_TYPES:
        raise engine.GraphApiError(422, FRAME_CARD, params)
    if owners & repository.keys_with(flow_id, FIELD, True):
        raise engine.GraphApiError(409, SUBFLOW_DISCARDED, params)


def require_changeable(flow_id: str, node_key: str, on: bool) -> Optional[dict]:
    """Inside the Flow guard, before the setting changes. Answers the Flow's active run (or None)."""
    from flowgate.flow.graph.time_machine.operation import require_no_operation
    require_no_operation(flow_id)
    memberships = _memberships(flow_id)
    _require_own_discard(flow_id, node_key, memberships)
    run = engine.active_run(flow_id)
    if not run:
        return None
    params = {"flow_id": flow_id, "run_id": run["run_id"], "status": run["status"]}
    if run["status"] == _STOPPING:
        raise engine.GraphApiError(409, "graph_run_locked", params)
    if on:
        states = {r["node_key"]: r["status"] for r in engine.node_runs(run["run_id"])}
        # a subflow card has no run of its own: it is as far as its end card
        inside = {key for members in memberships for key, owner in members.items() if owner == node_key}
        told_by = next((key for key in sorted(inside) if _node_type(flow_id, key) == SUBFLOW_END_NODE_TYPE), node_key)
        if states.get(told_by) == "done":
            raise engine.GraphApiError(409, DONE_NODE, {**params, "node_key": node_key})
        if told_by != node_key and states.get(told_by) == "open":
            raise engine.GraphApiError(409, SUBFLOW_MERGING, {**params, "node_key": node_key})
    return run


def _cancel_executions(run_id: str, node_key: str) -> list[str]:
    """Inside the guard: the card's live AI executions are asked to end. Answers the AI runs to kill after it."""
    from flowgate.flow.graph.run.execution import store as ledger
    from flowgate.flow.graph.store import run_store
    attempts = [r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id).where(_a.run_id == run_id, _a.node_key == node_key, _a.status == "active"))]
    kill: list[str] = []
    stamp = ledger.now()
    for attempt_id in attempts:
        kill += [r["ai_run_id"] for r in run_store._all(
            sa.select(_e.ai_run_id)
            .where(_e.attempt_id == attempt_id, _e.status.in_(["requested", "running"]), _e.ai_run_id.is_not(None)))]
        run_store._affected(
            sa.update(tables.graph_attempt_runs).where(_e.attempt_id == attempt_id, _e.status == "requested")
            .values(status="cancelled", ended_at=stamp))
        run_store._affected(
            sa.update(tables.graph_attempt_runs)
            .where(_e.attempt_id == attempt_id, _e.status == "running", _e.cancel_requested_at.is_(None))
            .values(cancel_requested_at=stamp, lease_touch_seq=_e.lease_touch_seq + 1))
    return kill


def kill(ai_run_ids) -> None:
    """Outside every guard: the existing process tree kill of the card's AI runs (best effort)."""
    if not ai_run_ids:
        return
    from flowgate.ai.invoke import service as ai_invoke_service
    for ai_run_id in dict.fromkeys(ai_run_ids):
        try:
            ai_invoke_service.cancel_run(ai_run_id)
        except Exception as exc:  # noqa: BLE001 — an AI run this process no longer has (404) is no failure
            try:
                gone = exc.status_code == 404
            except AttributeError:
                gone = False
            if not gone:
                log.warning("card discard could not cancel AI run %s", ai_run_id, exc_info=True)


def cancel_commands(asked) -> None:
    """Outside every guard: the workers of the card's commands that ``change`` asked to end are told now (best effort:
    a worker that is not told reads the request itself)."""
    if not asked:
        return
    try:
        graph_execution_hooks.call("cancel_card_commands", asked)
    except Exception:  # noqa: BLE001 - the discard stands and the commands are asked to end
        log.warning("card discard could not cancel its commands", exc_info=True)


def _put_back(ctx, run: dict, node_keys: frozenset, released: Optional[list]) -> None:
    """Inside the guard, a cancelled discard: the cards and the unfinished cards below them go back to pending
    (``release``). Nothing without the exclusive Stop gate (``write`` takes it), nothing that is not releasable."""
    from flowgate.flow.graph.run import release
    from flowgate.flow.graph.run.execution import fencing
    flow_id = ctx.flow_id
    if not fencing.exclusive_held(flow_id):
        return
    below = [release.downstream(flow_id, run, key) for key in sorted(node_keys)]
    wanted = set(node_keys).union(*below) - discarded(flow_id)
    keys = wanted & release.releasable(flow_id, ctx.run, run_statuses=release.UNLOCKED)
    if not keys:
        return
    attempts = release.release(ctx, keys, release.REASON_DISCARD, run_statuses=release.UNLOCKED)
    if released is not None:
        released.extend(attempts)


def change(flow_id: str, project_id: Optional[str], node_key: str, on: bool, reason: Optional[str],
           actor: Optional[str], released: Optional[list] = None,
           commands: Optional[list] = None, jobs: Optional[list] = None) -> tuple[bool, list[str]]:
    """Inside the Flow guard: discard (``on``) / cancel the discard of one card. Answers ``(changed, ai runs to kill
    after the guard)``. The caller checked the card exists. ``released`` (a list): filled with the attempts a cancel
    invalidated (``_put_back``), whose worktrees the caller removes after the guard. ``commands`` (a list): filled with
    the command requests a discard asked to end, for ``cancel_commands`` after the guard. ``jobs`` (a list): filled with
    the starts the settled run asks for, for ``run_service.run_jobs`` after the guard."""
    run = require_changeable(flow_id, node_key, on)
    before = repository.values(flow_id, node_key).get(FIELD) is True
    were = discarded(flow_id)
    to_kill: list[str] = []
    if on:
        repository.put(flow_id, node_key, FIELD, True, actor)
        if reason:
            repository.put(flow_id, node_key, REASON_FIELD, reason, actor)
        else:
            repository.remove(flow_id, node_key, REASON_FIELD)
    else:
        repository.remove(flow_id, node_key, FIELD)
        repository.remove(flow_id, node_key, REASON_FIELD)
    if on == before:
        return False, to_kill
    repository.bump_version(flow_id, node_key)
    # the card and, for a subflow card, the cards inside that take the change over
    turned = {node_key} | (were ^ discarded(flow_id))
    engine.publish_canvas_changed(project_id=project_id, flow_id=flow_id, reason=CANVAS_REASON, actor_user_id=actor,
                                  origin_client_id=None, node_keys=(node_key, *sorted(turned - {node_key})))
    if on:
        for key in sorted(turned):
            asked = graph_execution_hooks.call("ask_cancel_card_commands", flow_id, key) or ()
            if commands is not None:
                commands.extend(asked)
    if not run:
        return True, to_kill
    if on:
        for key in sorted(turned):
            to_kill += _cancel_executions(run["run_id"], key)
    ctx = engine.load_context(run, project_id, actor)
    for row in engine.node_runs(run["run_id"]):
        if row["node_key"] in turned:
            engine.emit_node_state(
                ctx, row["node_key"], row["status"], row["status"], CAUSE_DISCARDED if on else CAUSE_CANCELLED,
                row.get("result_doc_id"),
                note={"actor_user_id": actor, **({"payload": {"reason": reason}} if on and reason else {})})
    if not on:
        _put_back(ctx, run, frozenset(turned), released)
    from flowgate.flow.graph.run.execution import settle
    started: list = []
    try:
        settle.settle_run(engine.load_context(engine.run_by_id(run["run_id"]) or run, project_id, actor, started))
    except engine.GraphApiError:
        raise
    except Exception:  # noqa: BLE001 — the discard stands; the next settlement opens what it unblocked
        log.warning("card discard could not settle run %s", run["run_id"], exc_info=True)
    else:
        if jobs is not None:
            jobs.extend(started)
    return True, to_kill


def carry(flow_id: str, source_key: str, node_key: str, actor: Optional[str]) -> None:
    """Inside the draft save's Flow guard: ``node_key``, the new key an undo gave a deleted card, takes over the discard
    and the reason of ``source_key``, the key the card had. Nothing when that card was not discarded."""
    before = state_of(flow_id, source_key)
    if not before["discarded"]:
        return
    repository.put(flow_id, node_key, FIELD, True, actor)
    if before["discard_reason"]:
        repository.put(flow_id, node_key, REASON_FIELD, before["discard_reason"], actor)
    repository.bump_version(flow_id, node_key)


def write(group: dict, node_key: str, on: bool, reason: Any, user_id: Optional[str]) -> dict:
    """``POST /flows/{flow_id}/nodes/{node_key}/discard`` (``on``) / ``DELETE`` (cancel). Answers the card's discard
    state and whether it changed."""
    from flowgate.flow.card.settings.runtime import flow_access
    flow_id = group["group_id"]
    flow_access.require_writable(flow_id)
    if not repository.available():
        raise flow_access.GraphApiError(409, "card_settings_unavailable", {"flow_id": flow_id},
                                        message="Card settings are not available on this server yet.")
    try:
        text = clean_reason(reason) if on else None
    except ValueError as exc:
        raise flow_access.GraphApiError(422, "invalid_request", {"errors": [{"field": "reason", "reason": str(exc)}]},
                                        message="The reason must be text.") from exc
    out: dict = {}

    def body() -> dict:
        if repository.card_node(flow_id, node_key) is None:
            raise flow_access.GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                                            message="The card does not exist in this flow.")
        released: list = []
        commands: list = []
        jobs: list = []
        changed, to_kill = change(flow_id, group.get("project_id"), node_key, on, text, user_id, released, commands,
                                  jobs)
        out["kill"], out["released"], out["commands"], out["jobs"] = to_kill, released, commands, jobs
        return {"flow_id": flow_id, "node_key": node_key, "changed": changed, **state_of(flow_id, node_key)}

    if on:
        answer = flow_access.with_flow_guard(flow_id, body)
    else:
        # A cancelled discard puts the card back to pending — the Stop gate first, then the guard.
        from flowgate.flow.graph.run import release
        with release.fence(flow_id):
            answer = flow_access.with_flow_guard(flow_id, body)
        release.cleanup(out.get("released"))
    kill(out.get("kill"))
    cancel_commands(out.get("commands"))
    from flowgate.flow.graph.engine.run import service as run_service
    run_service.run_jobs(out.get("jobs") or [])
    return answer
