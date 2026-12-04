"""Flow lines (F116-2): the lines of a definition, the join rule of a placement, the "continue the line" choice and the
line pin.

- ``lines_of(flow_id, record)``: the lines of a stored draft / revision (``line_model.compute`` with the Flow's stored
  choices, pins and arrow connection order). The Canvas and the auto layout read them; a run never does (F116-3 will).
- ``require_join_rule``: called by ``graph_service.write_draft`` for the placement paths (a person's Canvas save, a
  chat's card placement). A new arrow that makes a plain card take arrows from two or more lines is refused (422
  ``graph_join_card_required``, "use a join card"). A violation the definition already had before this save, with no
  new arrow into it, stays allowed: a Flow drawn before the rule opens, saves and runs as it was (requirement 3.4).
- ``set_mainline``: ``PUT /flows/{flow_id}/graph/lines/mainline`` — which arrow of a branch card continues its line
  (``target`` null: back to the arrow connected first). Lines not pinned are renumbered at once; pinned ones keep theirs.
  A change that would move a card that has started (it ran on its line's branch) to another line is refused (409
  ``graph_line_mainline_started``, nothing stored).
- ``pin_line``: pins the line a card heads (its number never changes again). F116-3 calls it when it creates the line's
  branch; nothing in F116-2 does.
The same computation serves a Flow with or without a git repository (requirement 3.7).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import line_model
from flowgate.flow.graph.store import definition_store, line_store

JOIN_HINT = "Put a join card where the lines meet."


def lines_of(flow_id: str, record: Optional[dict]) -> line_model.Lines:
    record = record or {}
    return line_model.compute(record.get("nodes") or [], record.get("edges") or [],
                              line_store.mainlines(flow_id), line_store.pins(flow_id), line_store.edge_order(flow_id))


def new_arrows(edges: list, before: Iterable[Optional[dict]]) -> tuple[list, list]:
    """``(known_ids, new_ids)`` of a save: the arrow ids of the definitions it replaces (the stored draft first, then
    the latest revision), in stored order, and the ids of ``edges`` new to them (an arrow whose end moved is new)."""
    records = [r for r in before if r]
    known = list(dict.fromkeys(e["edge_id"] for r in records for e in r.get("edges") or []))
    old = {(e["edge_id"], e["source"], e["target"]) for r in records for e in r.get("edges") or []}
    return known, [e["edge_id"] for e in edges if (e["edge_id"], e["source"], e["target"]) not in old]


def record_arrows(flow_id: str, edges: list, before: Iterable[Optional[dict]]) -> None:
    """Inside the draft save's Flow guard, after the draft is written: record the connection order of the arrows new
    to the Flow (``line_store.record_edges``), so "the arrow connected first" never follows a request's list order."""
    known, new = new_arrows(edges, before)
    line_store.record_edges(flow_id, known, new)


def require_join_rule(flow_id: str, nodes: list, edges: list, before: Iterable[Optional[dict]] = ()) -> None:
    """Inside the draft save's Flow guard, before any write. ``before``: the definitions the save replaces (the stored
    draft and the latest revision): an arrow in either is not new."""
    records = [r for r in before if r]
    old_pairs = {(e["source"], e["target"]) for r in records for e in r.get("edges") or []}
    mainlines, pins = line_store.mainlines(flow_id), line_store.pins(flow_id)
    _known, moved = new_arrows(edges, records)
    stored_order = line_store.edge_order(flow_id)
    # the arrows this save connects take their sequence after every recorded one, in request order (as recorded)
    moved_ids = set(moved)
    order = {k: v for k, v in stored_order.items() if k not in moved_ids}
    after = line_model.compute(nodes, edges, mainlines, pins, order)
    if not after.violations:
        return
    baseline = line_model.compute(records[0].get("nodes") or [], records[0].get("edges") or [], mainlines, pins,
                                  stored_order) if records else None
    new_pairs = {(e["source"], e["target"]) for e in edges} - old_pairs
    refused = line_model.new_violations(after, baseline, new_pairs)
    if not refused:
        return
    out = []
    for v in refused:
        # per arrow: the line it carries (a branch arrow starting a new line carries that line, not its source's)
        fed = [{"source": s, "edge_id": e, "line_no": after.carried(s, t, e),
                "suffix": line_model.line_suffix(after.carried(s, t, e)), "source_line_no": after.line_of.get(s),
                "new": (s, v["node_key"]) in new_pairs}
               for e, s, t in after.edges if t == v["node_key"]]
        out.append({"node_key": v["node_key"], "lines": v["lines"], "sources": fed})
    raise GraphApiError(422, "graph_join_card_required", {
        "flow_id": flow_id, "node_keys": [v["node_key"] for v in refused], "refusals": out, "hint": JOIN_HINT},
        message="Only a join card can take arrows from two or more lines. Put a join card where the lines meet.")


def _definition(flow_id: str) -> Optional[dict]:
    draft = definition_store.draft(flow_id)
    if draft is not None:
        return draft
    latest = definition_store.latest_revision_no(flow_id)
    return definition_store.revision(flow_id, latest) if latest else None


def parse_mainline(body: Any) -> tuple[Optional[str], Optional[str], list[dict]]:
    errors: list[dict] = []
    if not isinstance(body, dict):
        return None, None, [{"field": "body", "reason": "not_an_object"}]
    unknown = sorted(set(body) - {"source", "target"})
    if unknown:
        errors.append({"field": unknown[0], "reason": "unknown_field"})
    source, target = body.get("source"), body.get("target")
    if not isinstance(source, str) or not source:
        errors.append({"field": "source", "reason": "not_a_node_key"})
    if "target" not in body or (target is not None and (not isinstance(target, str) or not target)):
        errors.append({"field": "target", "reason": "not_a_node_key_or_null"})
    return source, target, errors


def set_mainline(group: dict, user_id: str, source: str, target: Optional[str]) -> dict:
    """Store which arrow of ``source`` continues its line, in the Flow guard, and answer the lines computed again."""
    from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.engine.graph_service import require_writable
    flow_id = group["group_id"]
    require_writable(flow_id)

    def body() -> dict:
        if not line_store.available():
            raise GraphApiError(409, "graph_lines_unavailable", {"flow_id": flow_id})
        record = _definition(flow_id)
        edges = (record or {}).get("edges") or []
        targets = [e["target"] for e in edges if e["source"] == source]
        if target is not None and target not in targets:
            raise GraphApiError(422, "graph_line_mainline_invalid",
                                {"flow_id": flow_id, "source": source, "target": target, "targets": targets})
        if target is None and not any(n["node_key"] == source for n in (record or {}).get("nodes") or []):
            raise GraphApiError(422, "graph_line_mainline_invalid",
                                {"flow_id": flow_id, "source": source, "target": None, "targets": targets})
        _require_started_cards_stay(flow_id, record, source, target)
        line_store.set_mainline(flow_id, source, target, user_id)
        lines = lines_of(flow_id, record)
        publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="layout",
                               actor_user_id=user_id, origin_client_id=None)
        return {"flow_id": flow_id, "source": source, "target": target, **lines.as_wire(),
                "line_of": {k: lines.node_block(k) for k in lines.line_of}}

    return with_flow_guard(flow_id, body)


def _started_keys(flow_id: str) -> set:
    """The cards of the Flow's current run that have started (``editing.STARTED``: open / review / done / rejected)."""
    from flowgate.flow.graph.run.editing import STARTED
    from flowgate.flow.graph.store import run_store
    run = run_store.current_run(flow_id)
    if not run:
        return set()
    return {r["node_key"] for r in run_store.node_runs(run["run_id"]) if r["status"] in STARTED}


def _require_started_cards_stay(flow_id: str, record: Optional[dict], source: str, target: Optional[str]) -> None:
    """Inside ``set_mainline``'s Flow guard, before the choice is stored: a card that has started ran on its line's
    branch, so the new choice may not put it on another line (409 ``graph_line_mainline_started`` with the cards that
    would move). Line 1 has no pin, so a started card on it is kept here; cards not started yet are renumbered."""
    started = _started_keys(flow_id)
    if not started:
        return
    nodes, edges = (record or {}).get("nodes") or [], (record or {}).get("edges") or []
    current = line_store.mainlines(flow_id)
    chosen = dict(current)
    if target is None:
        chosen.pop(source, None)
    else:
        chosen[source] = target
    pins, order = line_store.pins(flow_id), line_store.edge_order(flow_id)
    before = line_model.compute(nodes, edges, current, pins, order)
    after = line_model.compute(nodes, edges, chosen, pins, order)
    moved = [k for k in started if before.line_of.get(k) is not None and before.line_of.get(k) != after.line_of.get(k)]
    if not moved:
        return
    from flowgate.flow.card.identity import card_numbers
    numbers = card_numbers.numbers(flow_id)
    moved.sort(key=lambda k: (numbers.get(k) is None, numbers.get(k) or 0, k))
    cards = [{"node_key": k, "card_no": numbers.get(k), "ref": f"#{numbers[k]}" if k in numbers else k} for k in moved]
    refs = ", ".join(c["ref"] for c in cards)
    raise GraphApiError(409, "graph_line_mainline_started", {
        "flow_id": flow_id, "source": source, "target": target, "node_keys": moved, "cards": cards},
        message=f"A card that has already started cannot move to another line. Cards that would move: {refs}")


def pin_line(flow_id: str, node_key: str) -> Optional[int]:
    """Inside the caller's Flow guard (F116-3, at the line's branch creation): pin the line ``node_key`` is on now, with
    ``node_key`` as its first card. Returns the pinned number (None: the card is on no line). Pinning again is a no-op."""
    lines = lines_of(flow_id, _definition(flow_id))
    number = lines.line_of.get(node_key)
    if number is None:
        return None
    line_store.pin(flow_id, number, node_key)
    return number
