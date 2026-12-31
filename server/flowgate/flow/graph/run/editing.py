"""guarded editing and immutable executed graph regions.

While the Flow's Graph run is running, paused or stopping (``chat_run_locked``), a chat call of the Flow (the group
conversation path, not an attempt's token) that asks for edit / edit-once / execute access is taken as a read call
(``token_service.resolve_chat_call_access``); only the wake-up call of a card run's chat is still refused
(``chat_source_refusal``, 409 ``graph_run_locked``) and retries. The Canvas / Inspector edit lock above is a separate
rule."""
import contextlib as _contextlib
import contextvars as _contextvars

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import bypass, subflow
from flowgate.flow.graph.store import definition_store, layout_store, run_store

LOCKED = frozenset({"running", "paused", "stopping"})
PROTECTED = frozenset({"done", "open", "review"})
# Run statuses that still take a save which only deletes discarded cards.
DISCARD_DELETE = frozenset({"running", "paused"})

_e = tables.graph_attempt_runs.c
_r = tables.graph_runs.c


def require_editable(flow_id: str, node_key=None, *, definition=None, candidate=None):
    """Inside the Flow guard; node_key adds the always-protected card check. An unfinished Graph Time Machine
    operation refuses every edit (409 ``graph_time_machine_in_progress``).
    ``definition`` (nodes, edges): True when a running / paused run takes it (``discard_deletion``).
    ``candidate`` (node keys, edge ids, new arrows of a save request): True when it may only delete discarded
    cards (and bypass them with new arrows)."""
    from flowgate.flow.graph.time_machine.operation import require_no_operation
    require_no_operation(flow_id)
    run = run_store.current_run(flow_id)
    if not run:
        return
    params = {"flow_id": flow_id, "run_id": run["run_id"], "status": run["status"]}
    from flowgate.delivery.gate.decisions.intake.run_hold import gate_live
    active = gate_live(run["run_id"])
    if active:
        params["reason"] = "gate_git_active"
    if run["status"] in LOCKED or active:
        if (definition is not None and not active and run["status"] in DISCARD_DELETE
                and discard_deletion(flow_id, run, *definition)):
            return True
        if (candidate is not None and not active and run["status"] in DISCARD_DELETE
                and discard_candidate(flow_id, run, *candidate)):
            return True
        raise GraphApiError(409, "graph_run_locked", params)
    # A discarded card is not protected (``protect_placement``), so an idle Flow deletes it.
    from flowgate.flow.graph.run import discard
    if node_key is not None and node_key not in discard.discarded(flow_id) and any(
            r["node_key"] == node_key and r["status"] in PROTECTED for r in run_store.node_runs(run["run_id"])):
        raise GraphApiError(409, "graph_node_protected", {**params, "node_key": node_key})


def _bypasses(before: dict, gone: set, kept: set, arrows) -> bool:
    """Every new arrow (``source``, ``target``, ``condition``) joins two kept cards along a path through deleted
    cards of the execution revision (A -> B -> C, B deleted: A -> C) and is not there already."""
    pairs = {(e["source"], e["target"]) for e in before["edges"] if e["source"] in kept and e["target"] in kept}
    for source, target, condition in arrows:
        if source not in kept or target not in kept or (source, target) in pairs:
            return False
        if not bypass.stands_in(before["edges"], gone, {"source": source, "target": target, "condition": condition}):
            return False
        pairs.add((source, target))
    return True


def discard_deletion(flow_id: str, run: dict, nodes: list, edges: list) -> bool:
    """The only change from the run's execution revision is deleted discarded cards and their arrows, and the
    arrows that bypass them (each joins the cards around a deleted card as the path through it did; a card the run
    waits for is never added, an arrow of the revision never changes)."""
    before = definition_store.revision(flow_id, int(run["revision_no"]))
    if before is None:
        return False
    from flowgate.flow.graph.run import discard
    gone = {n["node_key"] for n in before["nodes"]} - {n["node_key"] for n in nodes}
    if not gone or not gone <= discard.discarded(flow_id):
        return False
    kept = {n["node_key"]: n for n in before["nodes"] if n["node_key"] not in gone}
    arrows = {e["edge_id"]: e for e in before["edges"] if e["source"] not in gone and e["target"] not in gone}
    known = {e["edge_id"] for e in before["edges"]}
    new = [e for e in edges if e["edge_id"] not in known]
    return (kept == {n["node_key"]: n for n in nodes}
            and arrows == {e["edge_id"]: e for e in edges if e["edge_id"] in known}
            and _bypasses(before, gone, set(kept), [(e["source"], e["target"], e.get("condition")) for e in new]))


def discard_candidate(flow_id: str, run: dict, node_keys: set, edge_ids: set, new_arrows=()) -> bool:
    """A save request's keys only drop discarded cards of the execution revision (no new card), and its new
    arrows (``(source, target, condition)``, no id yet) only bypass them."""
    before = definition_store.revision(flow_id, int(run["revision_no"]))
    if before is None:
        return False
    from flowgate.flow.graph.run import discard
    keys = {n["node_key"] for n in before["nodes"]}
    gone = keys - node_keys
    return (bool(gone) and gone <= discard.discarded(flow_id) and node_keys <= keys
            and edge_ids <= {e["edge_id"] for e in before["edges"]}
            and _bypasses(before, gone, node_keys, new_arrows))


def _bypass_edge_ids(before: dict, gone: set, edges: list) -> set:
    """The arrows of ``edges`` new to the execution revision that only bypass its deleted discarded cards (``gone``)."""
    if not gone:
        return set()
    known = {e["edge_id"] for e in before["edges"]}
    return {e["edge_id"] for e in edges if e["edge_id"] not in known and bypass.stands_in(before["edges"], gone, e)}


def _unresolved_gates(flow_id: str, old: dict, rows: list) -> set:
    """a rejected confirm gate, and one waiting for its round split after an
    abandoned recovery, keep their definition and input edges until the Time Machine resolved them (no delete
    around the rework procedure)."""
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    gates = {k for k, n in old.items() if n.get("node_type") == "gate"}
    out = {r["node_key"] for r in rows if r["status"] == "rejected" and r["node_key"] in gates}
    out |= {k for k in gates if gate_decisions.reset_required(flow_id, k) is not None}
    from flowgate.delivery.gate.decisions import rounds
    out |= {r["node_key"] for r in gate_decisions.reservations_of_group(flow_id) if r["node_key"] in gates}
    out |= {r["target_key"] for r in rounds.unfinished(flow_id) if r.get("target_key") in gates}
    return out


def cards_in(flow_id: str, statuses, run=None) -> set:
    """The cards of the Flow's current run in one of ``statuses``, without the discarded ones."""
    from flowgate.flow.graph.run import discard
    run = run if run is not None else run_store.current_run(flow_id)
    if not run:
        return set()
    return {r["node_key"] for r in run_store.node_runs(run["run_id"]) if r["status"] in statuses} \
        - discard.discarded(flow_id)


def protected_cards(flow_id: str) -> set:
    """The cards whose definition and input arrows a save has to keep (``protect_definition``): the started ones and
    the unresolved confirm cards."""
    run = run_store.current_run(flow_id)
    before = definition_store.revision(flow_id, int(run["revision_no"])) if run else None
    if before is None:
        return set()
    started = cards_in(flow_id, PROTECTED, run)
    return started | subflow.entered(before["nodes"], started) | _unresolved_gates(
        flow_id, {n["node_key"]: n for n in before["nodes"]}, run_store.node_runs(run["run_id"]))


def chat_run_locked(group_id) -> bool:
    """The Flow's run is running, paused or stopping: a chat call asking for more than reading is taken as a read
    call (``token_service.card_holds_flow``)."""
    run = run_store.active_run(group_id) if group_id else None
    return bool(run) and run["status"] in LOCKED


def chat_source_refusal(group_id, locale=None) -> None:
    """The wake-up call of a card run's chat (``interaction.chat.runtime.card_followup``) asks for edit / edit-once
    source access while the Flow's run is locked (``token_service.resolve_chat_call_access``, before the token is
    written or an edit-once claim is taken). Refused with 409 ``graph_run_locked`` (the ai-invoke / token route
    ``detail`` shape: ``code``, ``message``, ``flow_id``, ``run_id``, ``status``); the wake-up retries. Every other
    chat call is taken as a read call instead."""
    run = run_store.active_run(group_id) if group_id else None
    if not run or run["status"] not in LOCKED:
        return
    from fastapi import HTTPException
    from flowgate.flow.graph.http.graph_messages import CHAT_SOURCE_LOCKED
    message = CHAT_SOURCE_LOCKED.get(locale or "ko") or CHAT_SOURCE_LOCKED["ko"]
    raise HTTPException(status_code=409, detail={"code": "graph_run_locked", "message": message, "flow_id": group_id,
                                                 "run_id": run["run_id"], "status": run["status"]})


def chat_read_observation(group_id) -> bool:
    """Stored execution state only; no reconcile, start, or Flow lock."""
    return bool(run_store._one(
        sa.select(_e.ai_run_id).select_from(tables.graph_attempt_runs)
        .join(tables.graph_runs, _r.run_id == _e.run_id)
        .where(_r.group_id == group_id, _e.status.in_(["requested", "running"])).limit(1)))


def require_settings_editable(flow_id: str) -> None:
    """A card's settings — its AI roles and Advanced settings included — follow
    the card's own running lock (``card_settings.runtime.run_reads.node_running``: an AI works on it now), not the run's
    status (``LOCKED``) nor the node's protected state (``PROTECTED``): a card that waits (ready, a person's writing, AI
    setup needed / unavailable, a question, an approval), is done or in error takes its settings. Only an unfinished
    Graph Time Machine operation still refuses them here (409 ``graph_time_machine_in_progress``). The structure lock of
    the definition (``require_editable``, ``protect_definition``) is unchanged."""
    from flowgate.flow.graph.time_machine.operation import require_no_operation
    require_no_operation(flow_id)


def settings_locked(flow_id: str, node_key: str) -> bool:
    """The settings refusal of ``require_settings_editable`` (the running lock is the caller's own)."""
    try:
        require_settings_editable(flow_id)
    except GraphApiError:
        return True
    return False


def _put_before(key: str, was: dict, now: dict, edges: list, placed) -> bool:
    """The only change of the arrows into ``key`` (``was`` -> ``now``, those out of placed cards left out) is that one
    card of ``placed``, new to the run, took one of them over: ``a -> key`` became ``a -> card -> key``, the condition
    of the arrow kept on the way into the card."""
    lost = [edge for edge_id, edge in was.items() if now.get(edge_id) != edge]
    if len(lost) != 1 or any(was.get(edge_id) != edge for edge_id, edge in now.items()):
        return False
    out = [e for e in edges if e["target"] == key and e["source"] in placed]
    if len(out) != 1 or out[0].get("condition") is not None:
        return False
    into = [e for e in edges if e["target"] == out[0]["source"]]
    return len(into) == 1 and (into[0]["source"], into[0].get("condition")) == (
        lost[0]["source"], lost[0].get("condition"))


def protect_definition(flow_id: str, nodes: list, edges: list, run=None, *, restore_missing=False,
                       ignore=frozenset(), placed=frozenset()) -> None:
    """Compare against the execution revision, never the mutable draft/latest revision.

    Called before draft side effects as well as confirmation and revision adoption.
    Retired identities cannot reappear; retained pending nodes may freely change.
    ``ignore``: started cards the caller puts back to pending before the definition is used
    (``revision.protect_run_definition``); they are judged as pending cards. An unresolved gate is never ignored.
    ``placed``: cards the server itself puts in (``run.source_card``); an arrow out of one changes no card's input, nor
    does it when such a card took over an arrow into one (``_put_before``).
    """
    run = run if run is not None else run_store.current_run(flow_id)
    if not run:
        return
    before = definition_store.revision(flow_id, int(run["revision_no"]))
    if before is None:
        raise GraphApiError(409, "revision_not_found", {"flow_id": flow_id})
    old = {n["node_key"]: n for n in before["nodes"]}
    new = {n["node_key"]: n for n in nodes}
    rows = run_store.node_runs(run["run_id"])
    from flowgate.flow.graph.run import discard
    discarded = discard.discarded(flow_id)
    protected = {r["node_key"] for r in rows if r["status"] in PROTECTED} - set(ignore) - discarded
    protected |= subflow.entered(before["nodes"], protected)       # the arrows into a subflow card are its start's
    protected |= _unresolved_gates(flow_id, old, rows)
    if restore_missing:
        # Repair omissions only. Definitions/inputs of present protected nodes remain immutable.
        missing = (protected & set(old)) - set(new)
        restored = set(missing)
        while missing:
            key = missing.pop()
            nodes.append(dict(old[key]))
            new[key] = nodes[-1]
            for edge in before["edges"]:
                if edge["target"] != key:
                    continue
                source = edge["source"]
                if source not in new and source in old and source not in restored:
                    restored.add(source)
                    missing.add(source)
        existing_edges = {e["edge_id"] for e in edges}
        edges.extend(dict(e) for e in before["edges"]
                     if e["target"] in restored and e["edge_id"] not in existing_edges)
    changed = {k for k in protected if old.get(k) != new.get(k) or k not in new}
    # A deleted discarded card takes its arrows into started cards with it, and the arrow that joins the card before it
    # to the started card in its place is no change of that card's input.
    gone = (discarded & set(old)) - set(new)
    joined = _bypass_edge_ids(before, gone, edges)
    def incoming(items, key, skip=frozenset()):
        return {e["edge_id"]: e for e in items
                if e["target"] == key and e["source"] not in skip and e["edge_id"] not in joined}
    for k in protected - changed:
        was, now = incoming(before["edges"], k, gone), incoming(edges, k, placed)
        if was != now and not _put_before(k, was, now, edges, set(placed) - set(old)):
            changed.add(k)
    if changed:
        raise GraphApiError(409, "graph_node_protected", {"flow_id": flow_id,
                            "run_id": run["run_id"], "node_keys": sorted(changed)})
    reused = set(new) & layout_store.retired_keys(flow_id)
    if reused:
        raise GraphApiError(409, "graph_node_key_reused", {"flow_id": flow_id, "node_keys": sorted(reused)})


# ── Card attach rule ───────────────────────────────────────────────────────────────────────
# A new arrow may not leave a card whose next card has started: open / review / done (``PROTECTED``) or a rejected
# card (the Time Machine puts it back to pending first; ``recovery.draft_restore.TRIGGER_STATES`` is the same set).
STARTED = PROTECTED | {"rejected"}
HUMAN = "human"
AI = "ai"
# Who the rule applies to. One line: to stop only the AI again, make it ``frozenset({AI})`` and flip the person's test
# expectations; no data changes.
ANCHOR_RULE_ACTORS = frozenset({HUMAN, AI})

_ACTOR = _contextvars.ContextVar("graph_editing_actor", default=HUMAN)


@_contextlib.contextmanager
def acting_as(actor: str):
    """Who saves the definition in this block (``HUMAN`` / ``AI``): the chat's placement and run start say ``AI``;
    every other path (the Canvas, a person's run button) is a person."""
    token = _ACTOR.set(actor)
    try:
        yield
    finally:
        _ACTOR.reset(token)


def current_actor() -> str:
    return _ACTOR.get()


def protect_placement(flow_id: str, nodes: list, edges: list, run=None, *, actor=None, ignore=frozenset(),
                      placed=frozenset()) -> None:
    """Refuse a new arrow out of a card whose next card has started (409 ``graph_anchor_closed``).

    Called next to ``protect_definition`` at the same three points: a draft save, a draft confirmation and the run's
    revision adoption. New arrows are found against the execution revision (never the mutable draft), by
    (source card, target card); an arrow whose end moved is new. Arrows already there are never judged, so a Flow that
    breaks the rule opens and saves as before; a Flow without a run takes cards anywhere. An arrow that only bypasses a
    deleted discarded card is not judged either, nor one into or out of a card the server itself puts in (``placed``).
    """
    actor = actor or current_actor()
    if actor not in ANCHOR_RULE_ACTORS:
        return
    run = run if run is not None else run_store.current_run(flow_id)
    if not run:
        return
    before = definition_store.revision(flow_id, int(run["revision_no"]))
    if before is None:
        raise GraphApiError(409, "revision_not_found", {"flow_id": flow_id})
    # A discarded card is never waited for (``discard``), so it closes no card before it either: its
    # node run keeps its open / review state, but it is left out of the started next cards here.
    from flowgate.flow.graph.run import discard
    started = {r["node_key"] for r in run_store.node_runs(run["run_id"]) if r["status"] in STARTED}
    discarded = discard.discarded(flow_id)
    started -= discarded
    # ``ignore``: started cards the caller puts back to pending first (``revision.protect_run_definition``).
    started -= set(ignore)
    if not started:
        return
    started |= subflow.entered(before["nodes"], started)
    old_pairs = {(e["source"], e["target"]) for e in before["edges"]}
    present = {n["node_key"] for n in nodes}
    joined = _bypass_edge_ids(before, (discarded & {n["node_key"] for n in before["nodes"]}) - present, edges)
    nexts: dict = {}
    for e in list(before["edges"]) + list(edges):
        nexts.setdefault(e["source"], set()).add(e["target"])
    # an arrow into a card of the execution revision that has not started and has an arrow into it there
    # (``waiting``, e.g. a join not opened yet) is not judged; a card with no arrow into it is judged like a new card.
    # Every other new arrow is judged as before. Into a new card (not in the execution revision): refused when a next
    # card of its source has started. Into a started card: an open / review / done one is refused first by
    # ``protect_definition`` (``graph_node_protected``); a rejected one that is not an unresolved gate is not protected
    # there, but it is itself a started next card of the source here, so the arrow is refused (``graph_anchor_closed``)
    # unless the caller puts it back to pending first (``ignore``).
    waiting = ({n["node_key"] for n in before["nodes"]} & {t for _, t in old_pairs}) - started
    blocked: dict = {}
    for e in edges:
        pair = (e["source"], e["target"])
        if pair in old_pairs or e["source"] not in present or e["target"] in waiting or e["edge_id"] in joined:
            continue
        if e["source"] in placed or e["target"] in placed:
            continue
        ran = sorted(nexts.get(e["source"], set()) & started)
        if ran:
            entry = blocked.setdefault(e["source"], {"node_key": e["source"], "started_next_node_keys": ran,
                                                     "new_target_node_keys": []})
            entry["new_target_node_keys"].append(e["target"])
    if not blocked:
        return
    known = {n["node_key"] for n in before["nodes"]}
    draft = definition_store.draft(flow_id)
    new_targets = {t for entry in blocked.values() for t in entry["new_target_node_keys"]}
    known |= {n["node_key"] for n in (draft or {}).get("nodes", []) if n["node_key"] not in new_targets}
    labels = {n["node_key"]: n.get("label") for n in list(before["nodes"]) + list(nodes)}
    attachable = [n["node_key"] for n in nodes
                  if n["node_key"] in known and not (nexts.get(n["node_key"], set()) & started)]
    from flowgate.flow.card.identity import card_numbers
    numbers = card_numbers.numbers(flow_id)
    attachable.sort(key=lambda k: (numbers.get(k) is None, numbers.get(k) or 0, k))
    cards = [{"node_key": k, "card_no": numbers.get(k), "ref": f"#{numbers[k]}" if k in numbers else k,
              "label": labels.get(k)} for k in attachable]
    for entry in blocked.values():
        entry["card_no"] = numbers.get(entry["node_key"])
    refs = ", ".join(c["ref"] for c in cards) or "-"
    raise GraphApiError(409, "graph_anchor_closed", {
        "flow_id": flow_id, "run_id": run["run_id"], "actor": actor,
        "node_keys": sorted(blocked), "blocked": [blocked[k] for k in sorted(blocked)],
        "attachable_node_keys": attachable, "attachable_cards": cards,
        "hint": "Attach the new card to one of attachable_cards (send it as `after`)."},
        message=f"A new card cannot follow a card whose next card has already started. Cards you can attach to: {refs}")
