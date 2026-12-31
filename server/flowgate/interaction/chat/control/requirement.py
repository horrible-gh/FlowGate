"""A chat places one start card — requirement (R) or bug (B) — in one guarded draft transaction.

Transport authorization is shared with work placement. Never ensure a start card before
the refusal checks: duplicate/ambiguous requests must not mutate the Flow.

R and B take the same rules: the start card of a Flow with no requirement / bug start card yet, placed alone. It
reuses the one unlinked root document of its own type, else creates an empty one; an unlinked root of the other type
never stands in for it. In a Flow confirmed with cards of source changes only it goes in front of them, connected and
bound (``_in_front``); anywhere else it is a draft card nothing connects yet.
"""
from flowgate.flow.card.documents import document_access as legacy, repository, slots
from flowgate.flow.graph.model import card_layout, draft_request as dr
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.engine import graph_service, root_start
from flowgate.flow.graph.engine.root_conversion_cards import ROOT_PALETTE_IDS
from flowgate.flow.graph.ports import card_settings_ports
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.run.source_card import late_root, layout
from flowgate.flow.graph.store import definition_store, layout_store

CLIENT_KEY = "tmp_chat_requirement"
ROOT_TYPES = ("R", "B")
START_X, START_Y = 0, 0   # where a placed start card is drawn
# the chat's next step after a start card. The kind-choice marker (``kind_tools.MARKER``) goes only under an
# answer that wrote the card's body, never under a card placed without one.
NEXT = ("The {kind} card is placed. Read or write its requirement line (card document edit, slot=requirement). "
        "When you write its body in this answer, end the answer with your bug/requirement judgement and its reason "
        "on one line, then the kind-choice marker as the last line: {marker}. "
        "Placed without a body: no marker. To append work cards, use this node_key as after.")


def _own_document(group, user_id, node, locale, candidates):
    """The requirement line of the start card ``node``: the one free document of its type, else a new empty one."""
    doc_type = node["doc_type"]
    slot = next(s for s in slots.card_slots("document", doc_type) if s.slot == slots.REQUIREMENT)
    doc_id = candidates[0] if candidates else legacy.create_document(group, node, slot, user_id, locale=locale)
    repository.insert(group["group_id"], node["node_key"], slot.slot, doc_type, doc_id, not candidates, 0, user_id)
    return doc_id


def _in_front(group, user_id, card, locale, candidates):
    """The start card of a Flow confirmed with cards of source changes only: bound, connected and drawn in front of
    the first of them, as when a root document is registered (``root_start``). ``(node key, document)``."""
    flow_id, doc_type = group["group_id"], card["doc_type"]
    drawn, key = layout.read(flow_id), late_root.new_card_key(flow_id)
    doc_id = _own_document(group, user_id, {"node_key": key, "doc_type": doc_type, "label": card["label"]}, locale,
                           candidates)
    late_root.put_in_front(group, {"doc_id": doc_id, "doc_type": doc_type}, ROOT_PALETTE_IDS[doc_type], card["label"],
                           user_id, locale, key)
    document_key = doc_key(doc_id)
    layout.save_start(flow_id, user_id, drawn, key, document_key, drawn.saved.get(document_key))
    return key, doc_id


def _in_draft(group, user_id, card, locale, candidates, record, version):
    """The start card added to the draft, connected to nothing. ``(node key, document)``."""
    flow_id, doc_type = group["group_id"], card["doc_type"]
    nodes = [root_start._node_input(i, n) for i, n in enumerate(record.get("nodes", []))]
    nodes.append(dr.NodeInput(index=len(nodes), node_key=None, client_key=CLIENT_KEY,
                              node_type="document", doc_type=doc_type,
                              palette_item_id=ROOT_PALETTE_IDS[doc_type], label=card["label"]))
    edges = [dr.EdgeInput(index=i, edge_id=e["edge_id"], client_key=None, source=e["source"],
                          target=e["target"], condition=e.get("condition"))
             for i, e in enumerate(record.get("edges", []))]
    request = dr.DraftRequest(draft_version=version, nodes=nodes, edges=edges)
    saved = graph_service.write_draft(group, user_id, request, None,
                                     registered_doc_types(group.get("project_id")), locale)
    key = saved["key_map"][CLIENT_KEY]
    node = next(n for n in definition_store.draft(flow_id)["nodes"] if n["node_key"] == key)
    line = next((r for r in repository.rows(flow_id, [key]) if r["slot"] == slots.REQUIREMENT), None)
    # The palette factory reuses the single free root of the card's type or creates the first root.
    # With only other roots / historical claimed roots it leaves the line empty;
    # this explicit start card placement still requires its own new empty document of its type.
    doc_id = line["doc_id"] if line else _own_document(group, user_id, node, locale, candidates)
    card_settings_ports.cards_created(group, user_id, [node])
    return key, doc_id


def _goes_in_front(group, doc_type, candidates):
    """The Flow waits for its first start card, and no other live root document could be meant instead."""
    flow_id = group["group_id"]
    return (doc_type in registered_doc_types(group.get("project_id")) and late_root.waits(flow_id)
            and all(d["doc_id"] in candidates for d in legacy.flow_documents(flow_id)
                    if legacy.is_alive(d, flow_id) and str(d.get("type_code") or "").upper() in ROOT_TYPES))


def place(group, user_id, card, locale, on_saved=None):
    """``on_saved`` (the account's asked layout preference): called in this guarded transaction after the start
    card is saved, so a refused request (409) never runs it."""
    from flowgate.interaction.chat.control import tidying
    from flowgate.interaction.chat.control.service import (
        NEXT_RELOCATED, _canvas_of, _definition, _drawn, relocated_cards, require_inside)
    from flowgate.interaction.chat.control.kind_tools import marker

    flow_id = group["group_id"]
    doc_type = card["doc_type"]
    if doc_type not in ROOT_TYPES:
        raise GraphApiError(422, "invalid_request", {"errors": [{"field": "cards[0].doc_type",
                                                                 "reason": "not_one_of:" + ",".join(ROOT_TYPES)}]})

    def save():
        record, version = _definition(flow_id)
        existing = [n for n in record.get("nodes", [])
                    if n.get("node_type") == "document" and n.get("doc_type") in ROOT_TYPES]
        if existing:
            raise GraphApiError(409, "chat_cards_start_exists", {
                "flow_id": flow_id, "cards": [
                    {k: n.get(k) for k in ("node_key", "doc_type", "label")} for n in existing]})
        claimed = repository.doc_ids(flow_id)
        candidates = sorted(d["doc_id"] for d in legacy.flow_documents(flow_id)
                            if legacy.is_alive(d, flow_id) and str(d.get("type_code") or "").upper() == doc_type
                            and d["doc_id"] not in claimed)
        if len(candidates) > 1:
            raise GraphApiError(409, "chat_cards_requirement_ambiguous",
                                {"flow_id": flow_id, "doc_type": doc_type, "doc_ids": candidates})
        drawn = _drawn(flow_id, _canvas_of(record, None)[0]) if card.get("at") else {}
        in_front = _goes_in_front(group, doc_type, candidates)
        key, doc_id = (_in_front(group, user_id, card, locale, candidates) if in_front
                       else _in_draft(group, user_id, card, locale, candidates, record, version))
        # the start card is drawn at (0, 0), or beside the card it goes in front of -- or at the x / y the request gives,
        # the nearest free place when a card is already there --, saved in this transaction, so it never falls to the
        # auto-placed draft row (x=0, y=320) and stays put when unlinked documents appear later. With a given place the
        # cards already there keep theirs.
        requested = {key: card["at"]} if card.get("at") else {}
        spots, taken_by = card_layout.free_requested(requested, drawn)
        if key in spots or not in_front:
            x, y = spots.get(key, (START_X, START_Y))
            require_inside(flow_id, {key: (x, y)})
            for other, at in drawn.items():
                layout_store.save_position_if_absent(flow_id, other, *at)
            layout_store.save_position(flow_id, key, x, y, user_id)
        if on_saved is not None:
            on_saved()
        root = {"node_key": key, "doc_type": doc_type, "doc_id": doc_id, "created": True}
        kind = "requirement" if doc_type == "R" else "bug"
        relocated = relocated_cards(requested, spots, taken_by)
        moved = {"layout": {"relocated": relocated}, "names": tidying.names(
            flow_id, definition_store.draft(flow_id)["nodes"], {key, *taken_by[key]})} if relocated else {}
        return {"flow_id": flow_id, "draft_version": _definition(flow_id)[1], "after": None,
                "root": root, "cards": [{"node_key": key, "label": card["label"], "doc_type": doc_type,
                                         "requirement": {"slot": slots.REQUIREMENT, "doc_id": doc_id}}],
                "gate": None, "defaults_used": [], **moved,
                "next": " ".join([NEXT.format(kind=kind, marker=marker(doc_id))] + ([NEXT_RELOCATED] if moved else []))}

    return with_flow_guard(flow_id, save)
