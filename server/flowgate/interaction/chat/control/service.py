"""Card placement and run start of a chat (stage 1). Everything is the Graph's own write path:

- placement: one whole-draft save (``graph_service.write_draft``: ownership, run lock, draft version, protected cards,
  card documents and new card settings), built on the current draft (else the latest revision), in one Flow guard
  with the start card it may add and the positions, so a refused placement keeps none of them;
- start: the draft, if any, confirmed against the latest revision (``confirm_service.confirm_revision``), then
  ``run_service.start_run`` in ``full`` mode (an idle or paused run goes on with the latest revision, as the Run
  button does).

A start refuses work cards whose instruction line has no body (409 ``chat_run_instruction_missing``) unless the
caller allows their instruction AI: the chat is meant to write the instruction itself (CH).

a chat places every palette work card (``WORK_TYPES``: work, test, research, the four design cards),
each the card a person drops from the palette (same ``palette_item_id``, default name and document lines). They all
have the three AI roles and an instruction line, so the role / settings checks and the empty instruction check of a
start (``missing_instructions``) cover them by their settings kind. The retired work plan card stays unplaceable.

(test server E2E):
- a new group's Flow has no card yet (its bug / requirement is a free document on the Canvas): placement starts the
  chain with a start card of the Flow's one live root (``placement`` ``new_root``); two live roots are ambiguous (409
  ``chat_cards_root_ambiguous``), none leaves it unplaceable (409 ``chat_cards_flow_empty``);
- a start answers why a card already waits instead of running (``waiting``: each node run's ``wait_reason`` /
  ``intervention``, e.g. ``manual_write_wait`` for a card with no AI), so the chat can tell the user the cause.

after the draft save a placement records the placing chat of each new work card (``owner``:
its CH conversation document, token, AI run, user; ``card_role_store``), the only chat the card role API
(``card_roles``) lets read or change that card's AI roles.

(decision 8): the chat chooses each card's AI roles itself. A placed card may carry ``roles``
(``{instruction|execution|review: {kind, provider_id?}}``, the card role PATCH grammar); they are checked before the
save (``placement_roles.precheck``: 422 ``ai_not_selectable``) and written in the draft save's own Flow guard after
the defaults were copied (``placement_roles.write``), so a refusal places nothing. The answer gives each card's roles
and where they came from (``chat`` / ``default`` / ``person`` / ``unset``); roles left on a default are listed in
``defaults_used`` for the chat to choose.

(CH seq 15-17): a placed card may also carry ``settings`` — its review count, restarts and
time limit (``run_settings``: a test card has only the review count), the values the person's AI tab offers. They are
checked before the save (422 with the field's ``choices``) and written in the same guard as the roles (one
``chat_card_setting_audit`` row per setting when the placing chat is known); the answer gives each card's values now.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import repository as card_lines_store
from flowgate.flow.card.documents import slots as cs
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model.graph_model import (
    JOIN_NODE_TYPE, NODE_KEY_PREFIX, SOURCE_CARD_PALETTE_IDS, SUBFLOW_NODE_TYPE, SUBFLOW_NODE_TYPES)
from flowgate.flow.graph.model.root_binding import doc_key, resolve_root
from flowgate.flow.graph.projection.flow_snapshot import alive_documents, read_snapshot, registered_doc_types
from flowgate.flow.graph.engine import graph_service, root_start, subflow_edit
from flowgate.flow.graph.engine.nodes import confirm as confirm_service
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.root_conversion_cards import ROOT_NAMES, ROOT_PALETTE_IDS
from flowgate.flow.graph.model import card_layout, card_tidy, subflow
from flowgate.flow.graph.model.run_request import parse_subflow
from flowgate.flow.graph.read import context as graph_context
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store, run_store

from flowgate.interaction.chat.control import (
    card_role_store, placement, placement_roles, run_settings, tidying, topology)
from flowgate.interaction.chat.edge import card_guard

# The place / layout request parsing lives in ``place_parse``. Every name this module used to define
# there is re-exported here, so ``flowgate.interaction.chat.control.service`` keeps its API.
from flowgate.interaction.chat.control.place_parse import (  # noqa: F401
    CARD_KINDS, JOIN_KIND, JOIN_NAMES, JOIN_PALETTE_ID, LAYOUT_FIELDS, MAX_CARDS, MIN_XY, OUTSIDE_NEXT, ROOT_DOC_TYPES,
    SUBFLOW_KIND, SUBFLOW_NAMES, SUBFLOW_PALETTE_ID, WORK_TYPES, _card_at, _invalid, _locale, is_join_card,
    is_subflow_card, parse_layout, parse_place, parse_target, require_inside,
)

_log = logging.getLogger(__name__)
PROTECTED = frozenset({"done", "open", "review"})
GATE_LABELS = {"ko": "확인", "ja": "確認", "en": "Confirm"}
RUN_FIELDS = ("run_id", "status", "revision_no", "mode", "subflow", "idle_reason", "open_node_keys",
              "pending_node_keys")
NEXT_AFTER_PLACE = ("Tell the user each card's AI and review count with a short reason. `arrows` are all the arrows drawn to "
                    "and from the new cards: say how the cards connect only from them. Once a card's instruction is "
                    "written its instruction AI is not used, so name no AI for it. If you tell the user what an "
                    "instruction holds, name every part of it, and never say it holds only some of them. Write each card's instruction "
                    "into its instruction line (card document edit, slot=instruction): the user's own words, facts you checked (file:line), what was decided and rejected, the done "
                    "criteria and what not to do. TS cards have a scenario line instead; no instruction is required for their start: "
                    "each comes with its card scenario (`scenario_id`, `scenario_api`). Register its cases through the scenario API "
                    "(POST `scenario_api.cases`, see help cards/test), check them in the card's [Scenario] window, and never write the TS "
                    "document or the old /documents/{ts_id}/test-spec routes (409 scenario_is_api_only). Then start the run (start_flow_run). "
                    + placement_roles.PLAIN_WORDS)
NEXT_DEFAULTS_USED = ("Roles in `defaults_used` came from the AI role group / account defaults, not from you: choose "
                      "them yourself (set_card_roles) unless the user asked for those defaults or no AI fits.")
NEXT_RELOCATED = ("Each card in `layout.relocated` stands at its x, y there, not where it was requested, because the cards "
                  "in its `taken_by` are already there: tell the user where it is now and why, with the names in `names`.")
NEXT_SUBFLOW = "A new subflow is empty: place its cards with `subflow` set to its node_key."
NEXT_AFTER_UNDO = ("Tell the user what each line of `facts` says, in their language: that is all this undo did. Of "
                   "a card that made room say only that, and never that every card stands as before the tidy. Stop "
                   "after the facts: do not say where the user first wanted a card and suggest no other move. "
                   + placement_roles.PLAIN_WORDS)
NEXT_AFTER_START = ("The cards now run (work AI, then review). End this answer right after the start: while this chat "
                    "call runs, the cards cannot start their AI. `followup.wakes` true: this chat is called again "
                    "when the run stops (card follow-up), so tell the user what you started and do not wait or poll "
                    "for the result. false: this chat is not called again; tell the user what you started and ask them "
                    "to send a message such as \"결과 봐\" when it is done; then read runs/current and the canvas and "
                    "answer from them.")
NEXT_WHEN_WAITING = ("Some cards already wait instead of running (`waiting`). manual_write_wait: the card has no AI for "
                     "that role, so it waits for a person; ask the user to set the card's AI (card settings) or write "
                     "it, then start the run again. ai_setup_required / ai_unavailable: the card's AI is not set up / "
                     "cannot run now (see detail). needs_intervention / system_error: a card in review that nothing "
                     "completes (see detail). Tell the user which card waits and why; never report the cause as unknown.")
WAIT_KEYS = ("code", "role", "stage", "seq", "detail")


# asked once when nothing decides where the chat's cards go (no request direction, no tidy Flow, no preference).
LAYOUT_QUESTION = ("Ask the user once how cards should be laid out: horizontal (next card to the right), vertical (next "
                   "card below) or auto (the server decides). Then place again with layout.preference set to the answer "
                   "(saved for this account: \"from now on vertical\"); layout.direction lays out only this placement "
                   "(\"vertical this time\") and saves nothing.")


def layout_preference(user_id: Optional[str]) -> Optional[str]:
    """The account's card layout preference (horizontal / vertical / auto); None: never chosen (or unreadable, logged)."""
    if not user_id:
        return None
    from flowgate.account.settings.repository import user_card_layout
    try:
        value = user_card_layout.get(user_id)
    except Exception:  # noqa: BLE001 - an unreadable preference is asked again, never a failed placement
        _log.warning("card layout preference read failed user=%s", user_id, exc_info=True)
        return None
    return value if value in card_layout.PREFERENCES else None


def _save_preference(user_id: Optional[str], wanted: dict) -> None:
    """``layout.preference`` of the request, saved for the account (\"from now on vertical\"). Called inside the
    placement's own guarded save, so a refused placement never changes the preference."""
    if user_id and wanted.get("preference"):
        from flowgate.account.settings.repository import user_card_layout
        user_card_layout.upsert(user_id, wanted["preference"])


def _drawn(flow_id: str, record: dict, target: Optional[str] = None) -> dict:
    """Where the definition's cards are drawn now (``context.drawn_positions``: the same positions the context read
    judges its ``layout`` on). ``record``: one canvas of the definition (``_canvas_of``); the inside of the subflow card
    ``target`` is taken as the Canvas draws it, since its cards without a stored place get that one stored."""
    if target is not None:
        from flowgate.flow.graph.canvas.canvas import drawn_positions
        return drawn_positions(flow_id, target)[target]
    return graph_context.drawn_positions(flow_id, record)


def _canvas_of(record: dict, target: Optional[str]) -> tuple[dict, Optional[str]]:
    """``(the cards and arrows of one canvas, the canvas a save of them names)``: the inside of the subflow card
    ``target``, else (None) the main canvas. A definition with no card inside a subflow is that record itself, and a save
    of it names no canvas."""
    nodes = record.get("nodes", [])
    if not subflow.membership(nodes):
        return record, None
    keys = subflow.canvas_keys(nodes, target)
    return {**record, "nodes": [n for n in nodes if n["node_key"] in keys],
            "edges": [e for e in record.get("edges", []) if e["source"] in keys and e["target"] in keys]}, \
        target or dr.MAIN_CANVAS


def _require_one_canvas(flow_id: str, record: dict, target: Optional[str], cards: list, after: Optional[str],
                        join: Optional[str], links: Optional[list]) -> None:
    """Inside a subflow no further subflow (422 ``subflow_nested``), and no new arrow from or to a card of another
    canvas (422 ``subflow_link_crosses``)."""
    if target is not None and any(is_subflow_card(c) for c in cards):
        raise GraphApiError(422, "subflow_nested", {"flow_id": flow_id, "node_keys": [target]},
                            message="A subflow cannot hold another subflow. Place it on the main canvas.")
    away = {n["node_key"] for n in record.get("nodes", []) if n.get("subflow_key") != target}
    arrows = [{"source": link["source"], "target": link["target"]} for link in links or []
              if {link["source"], link["target"]} & away]
    if after in away:
        arrows.append({"source": after, "target": "card:0" if cards else "$end"})
    if join in away:
        arrows.append({"source": f"card:{len(cards) - 1}" if cards else "$after", "target": join})
    if arrows:
        raise GraphApiError(422, "subflow_link_crosses", {"flow_id": flow_id, "arrows": arrows}, message=(
            "An arrow cannot go from one canvas to another. For a card inside a subflow set `subflow` to that "
            "subflow's node_key; on the main canvas use the subflow card itself."))


def _place_start_card(flow_id: str, key: str, direction: str, user_id: Optional[str]) -> None:
    """In the placement's Flow guard (``root_start.ensure_start_card`` saved no position: its root had none): the start
    card drawn where a chat's start card goes (``card_layout.START``, else past the cards already drawn), so it and the
    cards after it never fall to the auto draft row (y=320)."""
    record = definition_store.draft(flow_id) or {"nodes": [], "edges": []}
    x, y = card_layout.positions([], _drawn(flow_id, record), [key], direction)[key]
    require_inside(flow_id, {key: (x, y)})
    layout_store.save_position(flow_id, key, x, y, user_id)


def _memory(name: str, *args, default=None):
    """a read of ``layout_memory`` (the learned moves, the viewed width); unreadable: ``default``, logged."""
    try:
        return getattr(layout_memory, name)(*args)
    except Exception:  # noqa: BLE001 - the layout then falls back to its defaults, never a failed placement
        _log.warning("card layout memory read failed (%s)", name, exc_info=True)
        return default


def layout_plan(user_id: Optional[str], edges: list, drawn: dict, wanted: dict,
                fallback: Optional[str] = None, target: Optional[str] = None) -> Optional[dict]:
    """``card_tidy.plan`` for the cards of one canvas (``edges``, ``drawn``) with this account's preference, learned
    moves and viewed width. ``target``: the subflow card they are inside, where no line wraps. None: nothing decides the
    direction."""
    return card_tidy.plan(
        card_tidy.judge(edges, drawn), wanted.get("preference") or layout_preference(user_id),
        requested=wanted.get("direction"), wrap=wanted.get("wrap"), tidy=wanted.get("tidy", True),
        linked=card_tidy.linked(edges, drawn),
        samples=lambda: _memory("samples", user_id, default=[]), width=lambda: _memory("width", user_id),
        fallback=fallback, wraps=target is None)


def _plan(flow_id: str, user_id: Optional[str], wanted: dict, target: Optional[str] = None) -> dict:
    """This placement's layout (``card_tidy.plan``, the same decision the context read reports). ``direction``: the
    request's ``layout.direction`` -> the tidy Flow's own (``card_tidy.judge``) -> the preference (the one the request
    saves, else the stored one; auto: the direction learned from the user's moves, else horizontal). Nothing decides
    it: 409 ``layout_preference_required`` before anything is saved.

    ``tidy`` -- an untidy Flow with arrows is tidied first in that direction unless ``layout.tidy`` is false
    (also when the judgement found no axis of its own, e.g. linked cards drawn on one point);
    ``step`` -- the gap along it (a tidy Flow's own, else the auto mode's learned one); ``wrap`` / ``lane`` -- a Flow
    that already wraps keeps its shape and its longest line, the auto mode (or ``layout.wrap``) wraps at the Canvas
    width the user last looked at (``card_tidy.lane_of``).

    All of it is judged on the canvas the cards go on (``target``: the inside of that subflow card)."""
    record, _canvas = _canvas_of(_definition(flow_id)[0], target)
    edges = [(e["source"], e["target"]) for e in record.get("edges", [])]
    drawn = _drawn(flow_id, record, target)
    # no account to ask for (nor to save the answer in): horizontal
    planned = layout_plan(user_id, edges, drawn, wanted, None if user_id else card_layout.HORIZONTAL, target)
    if planned is None:
        raise GraphApiError(409, "layout_preference_required", {
            "flow_id": flow_id, "choices": list(card_layout.PREFERENCES), "next": LAYOUT_QUESTION})
    return planned


def _direction(flow_id: str, user_id: Optional[str], wanted: dict) -> str:
    """This placement's direction (``_plan``)."""
    return _plan(flow_id, user_id, wanted)["direction"]


def _placed_since(flow_id: str, record: dict, undo_id: str, undo: dict) -> dict[Optional[str], list[str]]:
    """``{canvas: [node_key]}`` (None: the main one) of the cards a chat placed with the tidy ``undo_id`` or later that
    still stand where it put them. A card the undo (its row ``undo``) puts back is none of them."""
    marks = layout_memory.placed_since(flow_id, undo_id)
    saved = layout_store.positions(flow_id)
    out: dict[Optional[str], list[str]] = {}
    for node in record.get("nodes", []):
        key = node["node_key"]
        if key in marks and key not in undo["positions"] and saved.get(key) == marks[key]:
            out.setdefault(node.get("subflow_key"), []).append(key)
    return out


def _drawn_direction(record: dict, canvas: Optional[str], at: dict) -> Optional[str]:
    """The direction most arrows of one canvas run in, its cards drawn ``at``."""
    edges = _canvas_of(record, canvas)[0].get("edges", [])
    return card_tidy.judge([(e["source"], e["target"]) for e in edges], at).direction


def undo_layout(group: dict, user_id: Optional[str], body: dict, wanted: dict, chat_doc_id: Optional[str] = None) -> dict:
    """``layout.undo_id`` (with ``user_words`` only, ``cards`` empty or absent): the cards a tidy moved go back to where they were,
    once, in the Flow guard. Cards a chat placed with that tidy or later stay, unless one overlaps another card of its
    canvas then: those of that canvas move together to free room (``card_layout.make_room``, answered in ``moved``).
    ``last``: the Flow's latest tidy, the only name a chat is told. The answer has no undo id and gives the cards'
    ``names`` and what happened to each as a sentence (``facts``). 404 ``layout_undo_unknown`` (not this Flow's, or no
    tidy yet), 409 ``layout_undo_used``, 422 ``layout_undo_not_asked`` (no message the user sent in the chat
    ``chat_doc_id`` after the tidy has those words: ``tidying.require_undo_asked``)."""
    from flowgate.flow.graph.canvas.canvas import current_node_keys, drawn_positions
    from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
    flow_id = group["group_id"]
    if set(body) - {"cards", "layout"} or body.get("cards") not in (None, []) or set(wanted) - {"undo_id", "user_words"}:
        raise _invalid("layout.undo_id", "undo_alone")
    asked = wanted["undo_id"].strip()

    def restore() -> tuple[dict, dict, dict, list]:
        graph_service.require_writable(flow_id)
        undo_id = (layout_memory.last_undo_id(flow_id) or asked) if asked == layout_memory.LAST_UNDO else asked
        row = layout_memory.undo_row(flow_id, undo_id)
        if row is None:
            raise tidying.undo_refused(404, "layout_undo_unknown", flow_id)
        if row["used"]:
            raise tidying.undo_refused(409, "layout_undo_used", flow_id)
        tidying.require_undo_asked(flow_id, undo_id, chat_doc_id, wanted.get("user_words"))
        keys = current_node_keys(flow_id)
        record = _definition(flow_id)[0]
        placed = _placed_since(flow_id, record, undo_id, row)
        # the direction the chat laid them out in, read while the tidy still stands
        directions = {canvas: _drawn_direction(record, canvas, at)
                      for canvas, at in drawn_positions(flow_id, *placed).items()} if placed else {}
        restored = {}
        for key, (x, y) in row["positions"].items():
            if key in keys:
                layout_store.save_position(flow_id, key, x, y, user_id)
                restored[key] = (x, y)
        moved: dict = {}
        stood: dict = {}
        room_for: dict = {}
        if placed:
            for canvas, at in drawn_positions(flow_id, *placed).items():
                stood.update(at)
                room = card_layout.make_room(at, placed[canvas], directions[canvas])
                moved.update(room)
                room_for.update(dict.fromkeys(room, card_layout.overlapped(at, placed[canvas])))
        for key, (x, y) in moved.items():
            layout_store.save_position(flow_id, key, x, y, user_id)
        layout_memory.move_marks(flow_id, moved)
        layout_memory.mark_undo_used(undo_id)
        if restored or moved:
            publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="layout",
                                   actor_user_id=user_id, origin_client_id=None, node_keys=sorted({*restored, *moved}))
        named = tidying.names(flow_id, record.get("nodes", []),
                              {*restored, *moved, *(k for crossed in room_for.values() for k in crossed)})
        return named, restored, moved, tidying.undo_facts(named, restored, moved, stood, room_for)

    def points(at: dict) -> dict:
        return {k: {"x": x, "y": y} for k, (x, y) in at.items()}

    names, restored, moved, facts = with_flow_guard(flow_id, restore)
    return {"flow_id": flow_id, "cards": [], "names": names, "facts": facts,
            "layout": {"restored": points(restored), "moved": points(moved)}, "next": NEXT_AFTER_UNDO}


def _tail_gate(record: dict, node_key: str) -> bool:
    """An existing confirm card with no arrow out: the chain inserted before it moves it to the chain's end."""
    return (any(n["node_key"] == node_key and placement.is_gate(n) for n in record.get("nodes", []))
            and not any(e["source"] == node_key for e in record.get("edges", [])))


def _definition(flow_id: str) -> tuple[dict, int]:
    """(the definition the chat changes, its draft version): the draft, else the latest revision as version 0
    (``context.edit_definition``: the same definition the context read judges its ``layout`` and delete answers on)."""
    return graph_context.edit_definition(flow_id)


def _root(flow_id: str) -> Optional[dict]:
    """The Flow's one live root (``doc_id``, ``doc_type``) a card-less definition starts from; None: no root."""
    status, candidates = resolve_root(alive_documents(read_snapshot(flow_id)))
    if status == "none":
        return None
    if status == "ambiguous":
        raise GraphApiError(409, "chat_cards_root_ambiguous",
                            {"flow_id": flow_id, "doc_ids": [d["doc_id"] for d in candidates]})
    doc = candidates[0]
    return {"doc_id": doc["doc_id"], "doc_type": str(doc.get("type_code") or "").upper()}


def _run_rows(flow_id: str) -> dict[str, dict]:
    run = run_store.current_run(flow_id)
    return {r["node_key"]: r for r in run_store.node_runs(run["run_id"])} if run else {}


def _instruction_line(flow_id: str, node_key: str, slot: str = cs.INSTRUCTION) -> dict:
    row = next((r for r in card_lines_store.rows(flow_id, [node_key]) if r["slot"] == slot), None)
    return {"slot": slot, "doc_id": row["doc_id"] if row else None}


def _record_owner(flow_id: str, node_keys: list[str], owner: Optional[dict]) -> bool:
    """the placing chat of each new card (``card_role_store.chat_placed_cards``), recorded after the draft save
    committed: the chat card role API and the chat's card delete ask it. Not the start card, which a chat never deletes.
    A failed record is logged and the placement stands: the cards then have no owner, the chat role API refuses them and
    a delete needs the user's words (fail closed), the user's card settings screen still sets their AI."""
    if not owner or not node_keys:
        return False
    try:
        if not card_role_store.available():
            return False
        card_role_store.record_placed(flow_id, node_keys, owner["chat_doc_id"], owner.get("token_id"),
                                      owner.get("ai_run_id"), owner.get("user_id"))
        return True
    except Exception:  # noqa: BLE001 - never a credential in the log: ids only
        _log.warning("chat card placement record failed flow=%s nodes=%s", flow_id, node_keys, exc_info=True)
        return False


def _kind(doc_type: str) -> Optional[str]:
    from flowgate.flow.card.settings import fields
    return fields.card_kind("document", doc_type)


def _precheck_settings(cards: list[dict], user_id=None) -> None:
    """every chosen run setting fits its card's kind and choices, before anything is saved."""
    if not any(card.get("settings") for card in cards):
        return
    run_settings.require_available()
    errors = []
    for i, card in enumerate(cards):
        if card.get("settings"):
            try:
                run_settings.check(_kind(card["doc_type"]), card["settings"], f"cards[{i}].settings", user_id=user_id)
            except GraphApiError as exc:
                errors += (exc.params or {}).get("errors") or []
    if errors:
        raise GraphApiError(422, "invalid_request", {"errors": errors}, message="The request does not fit this API.")


def _write_settings(flow_id: str, node_key: str, chosen: dict, user_id: str, owner: Optional[dict],
                    field: str) -> None:
    """In the draft save's guard: a new card's chosen run settings, the version moved once, audited per setting when
    the placing chat is known. A refusal rolls the whole placement back."""
    from flowgate.flow.card.settings import fields, repository, settings

    node = settings._card(flow_id, node_key)
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    changed, before, after = run_settings.write(flow_id, node_key, kind, chosen, user_id, field)
    if changed:
        repository.bump_version(flow_id, node_key)
    if owner and owner.get("chat_doc_id"):
        run_settings.audit(flow_id, node_key, chosen, before, after, changed,
                           repository.settings_version(flow_id, node_key), owner, user_id)


def _settings_summary(flow_id: str, node_key: str, doc_type: str) -> dict:
    """``{field: value now}`` of a placed card's chat run settings; empty when it cannot be read (never fails the
    committed placement)."""
    try:
        return run_settings.values(flow_id, node_key, _kind(doc_type))
    except Exception:  # noqa: BLE001
        return {}


def relocated_cards(requested: dict, at: dict, taken_by: dict) -> list[dict]:
    """The answer's ``layout.relocated``: the cards whose requested position was taken (``card_layout.free_requested``)."""
    return [{"node_key": key, "requested": dict(zip("xy", requested[key])), **dict(zip("xy", at[key])),
             "reason": "position_taken", "taken_by": blockers} for key, blockers in taken_by.items()]


def _tidy_first(flow_id: str, user_id: Optional[str], record: dict, drawn: dict, new: set, plan: dict,
                info: dict) -> dict:
    """in the draft save's guard: the cards already there (not the new ones) tidied in the placement's
    direction (``card_tidy.tidy``: their arrows as they were before this placement). The positions the moved cards
    had are kept under a new undo id. Returns the moved cards' new positions."""
    keys = [n["node_key"] for n in record.get("nodes", []) if n["node_key"] in drawn and n["node_key"] not in new]
    key_set = set(keys)
    edges = [(e["source"], e["target"]) for e in record.get("edges", [])
             if e["source"] in key_set and e["target"] in key_set]
    moved = tidying.moves(keys, edges, drawn, plan)
    if moved:
        info["undo_id"] = tidying.save(flow_id, user_id, moved, drawn)
        info["moved"] = sorted(moved)
    return moved


def _wrap_plan(current: dict, edges: list, base: dict, new: list, plan: dict, info: dict,
               gate: Optional[str] = None) -> dict:
    """the points of new cards that continue a chain without branch in the placement's wrap (``plan["wrap"]``):
    only when the new cards are the chain's tail and every card before them is drawn. ``gate``: the existing confirm
    card the new cards were inserted before (the chain's last card, no arrow out, its position saved when it was
    placed): it ends the wrapped tail, one wrap step after the last new card, so the new cards continue the line where
    it stood instead of falling back to a straight line. Else none (``positions`` lays them out: the auto mode's tree
    when the Flow branches)."""
    if not plan["wrap"]:
        return {}
    linked = {k for edge in edges for k in edge}
    keys = [n["node_key"] for n in current.get("nodes", []) if n["node_key"] in linked]
    chain = card_tidy.chain_order(keys, edges)
    if not chain:
        return {}
    new_set = set(new)
    ends_in_gate = gate is not None and gate not in new_set and len(chain) > 1 and chain[-1] == gate
    body = chain[:-1] if ends_in_gate else chain
    head = [k for k in body if k not in new_set]
    tail = body[len(head):]
    if not tail or body[:len(head)] != head or any(k not in new_set for k in tail) or any(k not in base for k in head):
        return {}
    if ends_in_gate:
        tail = tail + [gate]
    points = card_tidy.wrap_next([base[k] for k in head], len(tail), plan["direction"], plan["lane"], plan["wrap"],
                                 plan["step"])
    info["shape"] = plan["wrap"]
    return dict(zip(tail, points))


def _secure_scenarios(flow_id: str, user_id: Optional[str], nodes: list[dict], locale: str) -> None:
    """Each test (TS) card this placement made gets its card scenario now, in the draft save's own Flow guard: its
    anchor TS on the scenario line and the scenario row (``scenario_service.ensure_scenario_held``), so the chat
    registers cases through the scenario API right away. A refusal places nothing."""
    from fastapi import HTTPException
    from flowgate.flow.card.scenario import service as scenario_service
    for node in nodes:
        if not cs.is_test_card(node.get("node_type"), node.get("doc_type")):
            continue
        try:
            scenario_service.ensure_scenario_held(flow_id, node, by=user_id, locale=locale, created_via="human")
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
            raise GraphApiError(exc.status_code, str(detail.get("error") or "scenario_not_secured"),
                                {"flow_id": flow_id, "node_key": node["node_key"],
                                 **{k: v for k, v in detail.items() if k != "error"}}) from exc


def _scenario_of(flow_id: str, node_key: str) -> dict:
    """The placed test card's scenario id and where its cases go (``scenario_id`` None: not secured)."""
    from flowgate.delivery.verify.repository import scenario_store
    from flowgate.flow.card.settings import test_cycle
    row = scenario_store.get_scenario_for_card(flow_id, node_key)
    sid = row["scenario_id"] if row else None
    return {"scenario_id": sid, "scenario_api": test_cycle.api_places(flow_id, node_key, sid)}


def place(group: dict, user_id: str, body: Any, locale: Optional[str] = None, owner: Optional[dict] = None) -> dict:
    """Place the chat's work cards (and a confirm card when needed) on the Flow's draft. Nothing is confirmed or run.
    ``owner`` (``authz.owner``): the placing chat, recorded for each new work card. ``subflow`` in the body: the cards go
    inside that subflow card, without a confirm card."""
    flow_id = group["group_id"]
    wanted = parse_layout(body)
    if "undo_id" in wanted:
        # put a tidy back, nothing placed
        return undo_layout(group, user_id, body, wanted, (owner or {}).get("chat_doc_id"))
    if wanted.get("tidy") is False:
        tidying.require_asked(flow_id, (owner or {}).get("chat_doc_id"), wanted.get("user_words"))
    cards, after, want_gate = parse_place(body, locale)
    if cards and cards[0]["doc_type"] in ROOT_DOC_TYPES:
        from flowgate.interaction.chat.control import requirement
        # the asked preference is saved in the start card's own transaction, after its refusal checks
        return requirement.place(group, user_id, cards[0], _locale(locale),
                                 on_saved=lambda: _save_preference(user_id, wanted))
    links = topology.parse(body, len(cards))
    target = parse_target(body)
    if target is not None:
        # before the layout is judged: a subflow that is not there (404) or takes no card (409) asks for no direction
        whole = _definition(flow_id)[0]
        subflow_edit.frame_taking_cards(flow_id, whole, target)
        _require_one_canvas(flow_id, whole, target, cards, after, body.get("join"), links)
    placement_roles.precheck(cards, user_id)
    _precheck_settings(cards, user_id)
    # the direction first (409 layout_preference_required places nothing); the asked preference is saved in
    # the draft save's guard (``after_save``), so a refused placement leaves it as it was. With the tidy
    # judgement, the gap and the line wrap (``_plan``).
    plan = _plan(flow_id, user_id, wanted, target)
    direction = plan["direction"]

    def ensure_start() -> Optional[str]:
        key = root_start.ensure_start_card(group, user_id, _locale(locale))
        if key is not None and key not in layout_store.positions(flow_id):
            _place_start_card(flow_id, key, direction, user_id)     # same guard as the start card
        return key

    laid_out: dict = {}
    tidied: dict = {}
    wrapped: dict = {}
    relocated: list[dict] = []

    def guarded() -> tuple:
        # the start card, the cards and their positions are saved in one Flow guard, so a refused placement
        # (e.g. 409 ``chat_cards_position_outside``) keeps none of them.
        registered = registered_doc_types(group.get("project_id"))
        # the Flow's start card first, whatever the draft already holds (the one rule of
        # ``root_start``, also run when the root is registered); no edge is made to or from it here.
        # Explicit topology must not create a root before a rejected request.
        started = ensure_start() if links is None and target is None else None
        whole, version = _definition(flow_id)
        frame = subflow_edit.frame_taking_cards(flow_id, whole, target) if target is not None else None
        _require_one_canvas(flow_id, whole, target, cards, after, body.get("join"), links)
        if frame is not None and after == frame.end:
            raise _invalid("after", "end_card_has_no_next_card")
        record, canvas = _canvas_of(whole, target)      # the one canvas this placement reads and saves
        saved_at = layout_store.positions(flow_id)
        drawn = _drawn(flow_id, record, target)
        rows = _run_rows(flow_id)
        protected = {k for k, r in rows.items() if r.get("status") in PROTECTED}
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
        # A definition still without any card: no single live root to start from (none, or ambiguous: 409).
        root = _root(flow_id) if not record.get("nodes") else None
        try:
            if links is not None:
                chosen = topology.choose(record, protected, after, want_gate, body.get("join"), root, discarded, frame)
            else:
                chosen = placement.plan(record.get("nodes", []), record.get("edges", []), protected, after, want_gate,
                                        root_type=root["doc_type"] if root else None,
                                        root_keys=[doc_key(root["doc_id"])] if root else (), discarded=discarded,
                                        end=frame.end if frame is not None else None)
        except placement.PlacementError as exc:
            status = 404 if exc.code == "chat_cards_anchor_unknown" else 409
            raise GraphApiError(status, exc.code, {"flow_id": flow_id, **exc.params}) from exc
        root_card = None
        if chosen.new_root is not None:
            root_card = {"label": ROOT_NAMES[chosen.new_root][_locale(locale)],
                         "palette_item_id": ROOT_PALETTE_IDS[chosen.new_root]}
        if links is None:
            draft = placement.draft_body(record, version, chosen, cards, GATE_LABELS[_locale(locale)], root_card, canvas)
        else:
            draft = topology.draft_body(record, version, chosen, cards, GATE_LABELS[_locale(locale)], root_card, links,
                                        canvas, frame)
        request = dr.parse_draft(draft)
        if request.errors or request.draft_version is None:
            raise GraphApiError(422, "chat_cards_draft_invalid", {"flow_id": flow_id,
                                                                  "errors": dr.sort_errors(request.errors)})
        def write_roles(saved: dict) -> None:
            # the chat's chosen roles, in the draft save's guard after the defaults were copied
            keys = saved.get("key_map") or {}
            chosen = [(keys[f"{placement.CLIENT_NODE}{i}"], card["roles"]) for i, card in enumerate(cards)
                      if card.get("roles")]
            if chosen:
                placement_roles.write(flow_id, group.get("project_id"), user_id, chosen, owner)
            for i, card in enumerate(cards):
                if card.get("settings"):
                    _write_settings(flow_id, keys[f"{placement.CLIENT_NODE}{i}"], card["settings"], user_id, owner,
                                    f"cards[{i}].settings")

        def write_layout(saved: dict) -> None:
            # where the new cards (the new start card, the cards, the confirm card they end in) are drawn,
            # saved in the draft save's guard so they never fall to the auto rows. The cards already there keep the
            # place they are drawn at now (a saved position stays; ``save_position_if_absent`` never overwrites a
            # person's). An existing confirm card the chain is inserted before moves to the chain's end only when it
            # has no saved position, or when the new cards continue a line wrap: it then ends the wrapped tail
            # (``_wrap_plan``). A request that gives a position moves no card already there: nothing is tidied, that
            # confirm card stays too, and a requested place already taken gives way to the nearest free one.
            keys = saved.get("key_map") or {}
            current, _canvas = _canvas_of(definition_store.draft(flow_id) or {"nodes": [], "edges": []}, target)
            new, fixed = [], {}
            if chosen.new_root is not None:
                new.append(keys[placement.CLIENT_ROOT])
                fixed[keys[placement.CLIENT_ROOT]] = saved_at.get(doc_key(root["doc_id"]), card_layout.START)
            for i, card in enumerate(cards):
                new.append(keys[f"{placement.CLIENT_NODE}{i}"])
                if card.get("at") is not None:
                    fixed[keys[f"{placement.CLIENT_NODE}{i}"]] = card["at"]
            requested = {keys[f"{placement.CLIENT_NODE}{i}"]: card["at"] for i, card in enumerate(cards)
                         if card.get("at") is not None}
            tail_gate = None
            if chosen.new_gate and placement.CLIENT_GATE in keys:
                new.append(keys[placement.CLIENT_GATE])
            elif target is None and chosen.before is not None and _tail_gate(current, chosen.before):
                if chosen.before not in saved_at and not requested:
                    new.append(chosen.before)
                else:
                    tail_gate = chosen.before   # saved where it was placed; a wrap moves it to the chain's end
            edges_now = [(e["source"], e["target"]) for e in current.get("edges", [])]
            base = dict(drawn)
            if plan["tidy"] and target is None and not requested:
                base.update(_tidy_first(flow_id, user_id, record, drawn, set(new), plan, tidied))
            planned = _wrap_plan(current, edges_now, base, new, plan, wrapped, tail_gate)
            if tail_gate is not None and tail_gate in planned and not requested:
                new.append(tail_gate)           # laid out (and saved) with the new cards it ends
            drawn_there = {**base, **{k: p for k, p in fixed.items() if k not in requested}}
            spots_given, taken_by = card_layout.free_requested(requested, drawn_there)
            fixed.update(spots_given)
            relocated[:] = relocated_cards(requested, spots_given, taken_by)
            at = card_layout.positions(edges_now, base, new, direction, fixed, step=plan["step"], planned=planned)
            require_inside(flow_id, at)
            for key, (x, y) in base.items():
                if key not in saved_at and key not in at:
                    layout_store.save_position_if_absent(flow_id, key, x, y)
            for key, (x, y) in at.items():
                layout_store.save_position(flow_id, key, x, y, user_id)
            if target is not None and wanted.get("tidy") is not False and not requested:
                # inside a subflow the new cards go before its end card, which then has to stand behind them: the
                # canvas is tidied with the new cards in it. With a position the request gave nothing is tidied.
                spots = {**base, **at}
                moved = tidying.settle([n["node_key"] for n in current["nodes"] if n["node_key"] in spots], edges_now,
                                       spots, plan, frame.start)
                tidied["undo_id"] = tidying.save(flow_id, user_id, moved, spots)
                tidied["moved"] = sorted(k for k in moved if k not in at)
                at.update({k: p for k, p in moved.items() if k in at})
            laid_out.update(at)
            # the cards placed at a computed position, for the auto mode to learn from the user's moves
            before_of: dict = {}
            for source, follower in edges_now:
                before_of.setdefault(follower, source)
            layout_memory.mark_placed(flow_id, user_id, {k: (x, y, before_of.get(k)) for k, (x, y) in at.items()
                                                     if k not in fixed})

        def after_save(saved: dict) -> None:
            _save_preference(user_id, wanted)
            if chooses:
                write_roles(saved)
            write_layout(saved)

        chooses = any(c.get("roles") or c.get("settings") for c in cards)
        # the chat's save is the AI's placement: the card attach rule (409 ``graph_anchor_closed`` with the
        # cards it may attach to, answered as is) and the join rule (422 ``graph_join_card_required``) judge it as
        # the AI.
        with editing.acting_as(editing.AI):
            saved = graph_service.write_draft(group, user_id, request, None, registered, _locale(locale),
                                              join_rule=True)
            issued = {key for key in saved.get("key_map", {}).values() if key.startswith(NODE_KEY_PREFIX)}
            if issued:
                current = definition_store.draft(flow_id)
                created = [node for node in current["nodes"] if node["node_key"] in issued
                           and node["node_type"] not in SUBFLOW_NODE_TYPES]
                card_settings_ports.cards_created(group, user_id, created)
                _secure_scenarios(flow_id, user_id, created, _locale(locale))
            after_save(saved)
        return started, saved, record, root, chosen

    from flowgate.flow.graph.ports import card_settings_ports, graph_execution_hooks
    from flowgate.flow.graph.run import editing
    graph_service.require_writable(flow_id)
    started, saved, record, root, chosen = with_flow_guard(flow_id, guarded)
    key_map = saved.get("key_map") or {}
    placed = []
    insides = {made["node_key"]: made for made in saved.get("subflows") or []}
    for i, card in enumerate(cards):
        key = key_map[f"{placement.CLIENT_NODE}{i}"]
        if is_subflow_card(card):
            placed.append({"node_key": key, "label": card["label"], "node_type": SUBFLOW_NODE_TYPE, "doc_type": None,
                           "start_node_key": insides[key]["start_node_key"], "end_node_key": insides[key]["end_node_key"]})
            continue
        if is_join_card(card):
            placed.append({"node_key": key, "label": card["label"], "node_type": JOIN_NODE_TYPE, "doc_type": None})
            continue
        placed.append({"node_key": key, "label": card["label"], "doc_type": card["doc_type"],
                       cs.preparation_slot("document", card["doc_type"]): _instruction_line(
                           flow_id, key, cs.preparation_slot("document", card["doc_type"])),
                       "roles": placement_roles.summary(flow_id, key, card.get("roles")),
                       "clamped": any(name in run_settings.fields.SECOND_RANGES and value is not None
                                       and run_settings.fields.seconds_value({name: value}, name, value) != value
                                       for name, value in (card.get("settings") or {}).items()),
                       "settings": _settings_summary(flow_id, key, card["doc_type"]),
                       **(_scenario_of(flow_id, key) if card["doc_type"] == "TS" else {})})
    work = [card for card in placed if "roles" in card]             # a join card and a subflow card have no AI roles
    _record_owner(flow_id, [card["node_key"] for card in placed]
                  + ([key_map[placement.CLIENT_GATE]] if chosen.new_gate else []), owner)
    defaults = placement_roles.defaults_used({c["node_key"]: c["roles"] for c in work})
    gate = None
    if chosen.before is not None and any(n["node_key"] == chosen.before and placement.is_gate(n)
                                         for n in record.get("nodes", [])):
        gate = {"node_key": chosen.before, "created": False}
    elif chosen.new_gate:
        gate = {"node_key": key_map[placement.CLIENT_GATE], "created": True}
    start_card = None
    if chosen.new_root is not None:
        start_card = {"node_key": key_map[placement.CLIENT_ROOT], "doc_type": chosen.new_root,
                      "doc_id": root["doc_id"], "created": True}
    elif started is not None:
        made = _root(flow_id)
        start_card = {"node_key": started, "doc_type": made["doc_type"] if made else None,
                      "doc_id": made["doc_id"] if made else None, "created": True}
    after_it = _definition(flow_id)[0]
    return {"flow_id": flow_id, "draft_version": saved.get("draft_version"),
            "after": key_map.get(chosen.anchor, chosen.anchor), "root": start_card,
            **({"subflow": target} if target is not None else {}),
            "cards": placed, "gate": gate, "defaults_used": defaults,
            "names": tidying.names(flow_id, after_it.get("nodes", []), {
                *laid_out, *tidied.get("moved", []), *(k for card in relocated for k in card["taken_by"])}),
            "arrows": tidying.arrows(flow_id, after_it, laid_out),
            "layout": {"direction": direction, "preference": wanted.get("preference") or layout_preference(user_id),
                       "positions": {key: {"x": x, "y": y} for key, (x, y) in laid_out.items()},
                       # the tidy judgement before this placement, the tidy it caused (undo_id puts it
                       # back) and the line wrap it followed
                       "judgement": plan["judged"].as_dict(), "tidied": sorted(tidied.get("moved", [])),
                       "undo_id": tidied.get("undo_id"), "wrap": wrapped.get("shape"),
                       **({"relocated": relocated} if relocated else {}),
                       **({"learned": {"direction": plan["learned"][0], "gap": plan["learned"][1]}}
                          if plan["learned"] else {})},
            **({"join": body.get("join")} if links is not None else {}),
            "next": " ".join(([NEXT_AFTER_PLACE] if work or not insides else [])
                             + ([NEXT_DEFAULTS_USED] if defaults else []) + ([NEXT_SUBFLOW] if insides else [])
                             + ([NEXT_RELOCATED] if relocated else []))}


def parse_start(body: Any) -> tuple[bool, Optional[str]]:
    """``(allow_instruction_ai, subflow)``: ``subflow`` (a subflow card's node key) runs only the cards inside it."""
    if body is None:
        return False, None
    if not isinstance(body, dict):
        raise _invalid("body", "not_an_object")
    unknown = set(body) - {"allow_instruction_ai", "expected_context", "subflow"}
    if "expected_context" in body and not isinstance(body["expected_context"], dict):
        raise _invalid("expected_context", "not_an_object")
    if unknown:
        raise _invalid(sorted(unknown)[0], "unknown_field")
    allow = body.get("allow_instruction_ai", False)
    if not isinstance(allow, bool):
        raise _invalid("allow_instruction_ai", "not_a_boolean")
    subflow_key, errors = parse_subflow(body)
    if errors:
        raise _invalid(errors[0]["field"], errors[0]["reason"])
    return allow, subflow_key


def missing_instructions(flow_id: str, record: dict, subflow_key: Optional[str] = None) -> list[str]:
    """Work cards still to run whose instruction line has no written body (the instruction AI would write one):
    TS starts from its scenario and has no instruction prerequisite. A card inside a subflow that no run takes is not
    asked; ``subflow_key``: only the cards inside that subflow are."""
    rows = _run_rows(flow_id)
    out = []
    for node in subflow.expand(record).get("nodes", []):
        if subflow_key is not None and node.get("subflow_key") != subflow_key:
            continue
        if (node.get("node_type") != "document" or node.get("doc_type") not in WORK_TYPES
                or node.get("doc_type") == "TS"):
            continue
        if node.get("palette_item_id") in SOURCE_CARD_PALETTE_IDS:
            continue                                    # the server runs it: there is no instruction to write
        if (rows.get(node["node_key"]) or {}).get("status") in PROTECTED:
            continue
        if card_lines.instruction_omitted(flow_id, node["node_key"], cs.INSTRUCTION, node.get("doc_type")):
            continue
        line = card_lines.line_document(flow_id, node["node_key"], cs.INSTRUCTION, node.get("node_type"),
                                        node.get("doc_type"))
        if line is None:
            continue                                    # the card has no instruction line
        if not card_lines.has_body(line.get("document")):
            out.append(node["node_key"])
    return sorted(out)


def _picked(value: Any, keys: tuple) -> Optional[dict]:
    return {k: value.get(k) for k in keys} if isinstance(value, dict) else None


def _node_run_view(n: dict) -> dict:
    dispatch = n.get("dispatch") if isinstance(n.get("dispatch"), dict) else {}
    return {"node_key": n.get("node_key"), "status": n.get("status"), "stage": n.get("stage"),
            "wait_reason": _picked(n.get("wait_reason"), WAIT_KEYS),
            "intervention": _picked(n.get("intervention"), ("kind", "reason")),
            "error_code": dispatch.get("error_code")}


def _run_view(run: Optional[dict]) -> Optional[dict]:
    if not isinstance(run, dict):
        return None
    out = {k: run.get(k) for k in RUN_FIELDS if k in run}
    if isinstance(run.get("node_runs"), list):
        out["node_runs"] = [_node_run_view(n) for n in run["node_runs"] if isinstance(n, dict)]
    return out


def waiting(view: Optional[dict]) -> list[dict]:
    """The cards that wait instead of running, with why (a node run's ``wait_reason``, else its ``intervention``)."""
    out = []
    for n in (view or {}).get("node_runs") or []:
        wait, held = n.get("wait_reason"), n.get("intervention")
        if wait:
            out.append({"node_key": n["node_key"], "reason": wait.get("code"), "role": wait.get("role"),
                        "stage": wait.get("stage"), "detail": wait.get("detail")})
        elif held:
            out.append({"node_key": n["node_key"], "reason": held.get("kind"), "role": None,
                        "stage": n.get("stage"), "detail": held.get("reason")})
    return out


def start(group: dict, user_id: str, body: Any = None, token: Optional[dict] = None) -> dict:
    """Confirm the chat's draft (when there is one) and start / go on with the Flow's run in ``full`` mode, for the
    whole Flow or for the cards inside one subflow (``subflow``). ``token``: the chat's own, whose edge level may
    refuse a work card (``edge.card_guard``)."""
    flow_id = group["group_id"]
    allow, subflow_key = parse_start(body)
    from flowgate.flow.graph.run import editing
    with editing.acting_as(editing.AI):          # the confirmation and the adoption judge the AI's cards
        return _start(group, user_id, body, flow_id, allow, subflow_key, token)


def _start(group: dict, user_id: str, body: Any, flow_id: str, allow: bool, subflow_key: Optional[str],
           token: Optional[dict]) -> dict:
    draft = definition_store.draft(flow_id)
    latest = definition_store.latest_revision_no(flow_id)
    record = draft if draft is not None else (definition_store.revision(flow_id, latest) if latest else None)
    if record is None:
        raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": None})
    if subflow_key is not None and subflow_key not in subflow.frames(record["nodes"]):
        raise GraphApiError(404, "subflow_not_found", {"flow_id": flow_id, "subflow_key": subflow_key})
    if not allow:
        missing = missing_instructions(flow_id, record, subflow_key)
        if missing:
            raise GraphApiError(409, "chat_run_instruction_missing", {"flow_id": flow_id, "node_keys": missing})
    expected = (body or {}).get("expected_context")
    if expected is not None:
        from flowgate.flow.graph.run.recovery import basis as recovery_basis
        recovery_basis.require_context(group, expected, expected.get("node_key"))
    card_guard.require_start(token, flow_id, record, subflow_key)
    confirmed = None
    if draft is not None:
        confirmed = confirm_service.confirm_revision(group, user_id, int(draft["draft_version"]), latest,
                                                     None)["revision_no"]
    if expected is not None:
        from flowgate.flow.graph.run.recovery.start import CheckedStart
        result = run_service.start_run(group, user_id, None, "full", None,
                                       recovery=CheckedStart(group, expected, confirmed), subflow=subflow_key)
    else:
        result = run_service.start_run(group, user_id, None, "full", None, subflow=subflow_key)
    view = _run_view(result.get("run"))
    waits = waiting(view)
    return {"flow_id": flow_id, "confirmed_revision_no": confirmed, "run": view, "waiting": waits,
            "next": (NEXT_WHEN_WAITING + " " + NEXT_AFTER_START) if waits else NEXT_AFTER_START}
