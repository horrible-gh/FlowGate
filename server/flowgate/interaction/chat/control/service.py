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
import math
from typing import Any, Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import repository as card_lines_store
from flowgate.flow.card.documents import slots as cs
from flowgate.flow.graph.model import draft_request as dr
from flowgate.flow.graph.model.graph_model import JOIN_NODE_TYPE, LABEL_MAX_LEN, NODE_KEY_PREFIX
from flowgate.flow.graph.model.root_binding import doc_key, resolve_root
from flowgate.flow.graph.projection.flow_snapshot import alive_documents, read_snapshot, registered_doc_types
from flowgate.flow.graph.engine import graph_service, root_start
from flowgate.flow.graph.engine.nodes import confirm as confirm_service
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.node_title_names import PALETTE_KEY_OF_DOC_TYPE, PALETTE_NAMES
from flowgate.flow.graph.engine.root_conversion_cards import ROOT_NAMES, ROOT_PALETTE_IDS
from flowgate.flow.graph.model import card_layout, card_tidy
from flowgate.flow.graph.read import context as graph_context
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store, run_store

from flowgate.interaction.chat.control import card_role_store, placement, placement_roles, run_settings, topology

_log = logging.getLogger(__name__)
# every work card a person can still drop from the Designer palette: work, test, research and the four design cards.
# The work plan card (WP) is retired: a draft save refuses a new one (422 ``work_plan_retired``,
# ``graph_service.write_draft``), so a chat cannot place it either. R and B are placed alone through
# the start card path (``requirement``). Standalone confirm, [+] custom and apply (T2) are not chat-placeable.
WORK_TYPES = ("T", "TS", "N", "D", "P", "L", "DB")
# the start cards a chat places alone on an empty Flow: R requirement, B bug (the same rules).
ROOT_DOC_TYPES = ("R", "B")
MAX_CARDS = 5
PROTECTED = frozenset({"done", "open", "review"})
GATE_LABELS = {"ko": "확인", "ja": "確認", "en": "Confirm"}
RUN_FIELDS = ("run_id", "status", "revision_no", "mode", "idle_reason", "open_node_keys", "pending_node_keys")
NEXT_AFTER_PLACE = ("Tell the user each card's AI and review count with a short reason. Write each card's instruction "
                    "into its instruction line (card document edit, slot=instruction): the user's own words, facts you checked (file:line), what was decided and rejected, the done "
                    "criteria and what not to do. TS cards have a scenario line instead; no instruction is required for their start: "
                    "each comes with its card scenario (`scenario_id`, `scenario_api`). Register its cases through the scenario API "
                    "(POST `scenario_api.cases`, see help cards/test), check them in the card's [Scenario] window, and never write the TS "
                    "document or the old /documents/{ts_id}/test-spec routes (409 scenario_is_api_only). Then start the run (start_flow_run).")
NEXT_DEFAULTS_USED = ("Roles in `defaults_used` came from the AI role group / account defaults, not from you: choose "
                      "them yourself (set_card_roles) unless the user asked for those defaults or no AI fits.")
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


def _invalid(field: str, reason: str) -> GraphApiError:
    return GraphApiError(422, "invalid_request", {"errors": [{"field": field, "reason": reason}]})


# a join card the chat places (``cards[i].kind`` ``join``): no document, no roles, no settings; its default name.
JOIN_KIND = "join"
JOIN_PALETTE_ID = "join"
JOIN_NAMES = {"ko": "합류", "en": "Join", "ja": "合流"}


def is_join_card(card: dict) -> bool:
    return card.get("node_type") == JOIN_NODE_TYPE


def _join_card(item: dict, i: int, locale: Optional[str]) -> dict:
    """A ``cards[i]`` item with ``kind``: only ``join`` (a join card, requirement 3.3), with an optional label and
    nothing else (it has no document type, AI roles or run settings)."""
    if item.get("kind") != JOIN_KIND:
        raise _invalid(f"cards[{i}].kind", "not_one_of:" + JOIN_KIND)
    for name in ("doc_type", "roles", "settings"):
        if name in item:
            raise _invalid(f"cards[{i}].{name}", "not_applicable_to_join_card")
    label = item.get("label")
    if label is None:
        label = JOIN_NAMES[_locale(locale)]
    if not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX_LEN:
        raise _invalid(f"cards[{i}].label", "label_length")
    return {"node_type": JOIN_NODE_TYPE, "doc_type": None, "label": label.strip(), "palette_item_id": JOIN_PALETTE_ID}


def _locale(locale: Optional[str]) -> str:
    return locale if locale in ("ko", "ja", "en") else "ko"


def parse_place(body: Any, locale: Optional[str]) -> tuple[list[dict], Optional[str], bool]:
    if not isinstance(body, dict):
        raise _invalid("body", "not_an_object")
    unknown = set(body) - {"cards", "after", "gate", "links", "join", "layout"}
    if unknown:
        raise _invalid(sorted(unknown)[0], "unknown_field")
    raw = body.get("cards")
    if not isinstance(raw, list) or (not raw and "links" not in body):
        raise _invalid("cards", "required_non_empty_list")
    if len(raw) > MAX_CARDS:
        raise _invalid("cards", f"at_most_{MAX_CARDS}")
    cards = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) - {"label", "doc_type", "roles", "settings", "kind", "x", "y"}:
            raise _invalid(f"cards[{i}]", "only_label_doc_type_roles_and_settings")
        at = _card_at(item, i)
        if "kind" in item:
            card = _join_card(item, i, locale)                  # a join card where the lines meet
            if at is not None:
                card["at"] = at
            cards.append(card)
            continue
        doc_type = item.get("doc_type", "T")
        if doc_type not in WORK_TYPES + ROOT_DOC_TYPES:
            raise _invalid(f"cards[{i}].doc_type", "not_one_of:" + ",".join(WORK_TYPES + ROOT_DOC_TYPES))
        root_type = doc_type in ROOT_DOC_TYPES
        palette = ROOT_PALETTE_IDS[doc_type] if root_type else PALETTE_KEY_OF_DOC_TYPE[doc_type]
        label = item.get("label")
        if label is None:
            label = (ROOT_NAMES[doc_type] if root_type else PALETTE_NAMES[palette])[_locale(locale)]
        if not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX_LEN:
            raise _invalid(f"cards[{i}].label", "label_length")
        card = {"doc_type": doc_type, "label": label.strip(), "palette_item_id": palette}
        if at is not None:
            card["at"] = at
        roles = placement_roles.parse_card_roles(item.get("roles"), f"cards[{i}].roles")
        if roles:
            card["roles"] = roles
        chosen_settings = run_settings.parse(item.get("settings"), f"cards[{i}].settings")
        if chosen_settings:
            card["settings"] = chosen_settings
        cards.append(card)
    # R and B alike: the start card of an empty Flow, alone, with no roles / settings / topology.
    # The refusal reasons keep their requirement names: B takes the same rules.
    if any(c["doc_type"] in ROOT_DOC_TYPES for c in cards):
        if len(cards) != 1:
            raise _invalid("cards", "requirement_must_be_alone")
        for field in ("roles", "settings"):            # x / y: where the start card is drawn
            if field in raw[0]:
                raise _invalid(f"cards[0].{field}", "not_applicable_to_requirement")
        for field in ("after", "links", "join"):
            if field in body:
                raise _invalid(field, "not_applicable_to_requirement")
        if "gate" in body and body["gate"] is not False:
            raise _invalid("gate", "requirement_has_no_gate")
        return cards, None, False
    after = body.get("after")
    if after is not None and (not isinstance(after, str) or not after):
        raise _invalid("after", "not_a_node_key")
    gate = body.get("gate", True)
    if not isinstance(gate, bool):
        raise _invalid("gate", "not_a_boolean")
    topology.parse(body, len(cards))
    return cards, after, gate


# asked once when nothing decides where the chat's cards go (no request direction, no tidy Flow, no preference).
LAYOUT_QUESTION = ("Ask the user once how cards should be laid out: horizontal (next card to the right), vertical (next "
                   "card below) or auto (the server decides). Then place again with layout.preference set to the answer "
                   "(saved for this account: \"from now on vertical\"); layout.direction lays out only this placement "
                   "(\"vertical this time\") and saves nothing.")


# The Canvas edge a person cannot cross (x=0, y=0); a card is never saved above or left of it.
MIN_XY = 0
OUTSIDE_NEXT = "Place again with x >= 0 and y >= 0, or omit x and y to let the server compute the position."


def _card_at(item: dict, i: int) -> Optional[tuple[float, float]]:
    """a card's chosen position (``x`` and ``y`` together, Canvas coordinates), else None: the server computes
    it (``card_layout``). A value below ``MIN_XY``: 422, nothing saved."""
    if "x" not in item and "y" not in item:
        return None
    for name in ("x", "y"):
        value = item.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise _invalid(f"cards[{i}].{name}", "x_and_y_numbers_required")
    errors = [{"field": f"cards[{i}].{name}", "reason": "below_minimum", "value": item[name], "minimum": MIN_XY}
              for name in ("x", "y") if item[name] < MIN_XY]
    if errors:
        raise GraphApiError(422, "invalid_request", {"errors": errors, "next": OUTSIDE_NEXT})
    return float(item["x"]), float(item["y"])


def require_inside(flow_id: str, positions: dict) -> None:
    """The positions a placement newly decided (``{node_key: (x, y)}``), before they are saved: one below
    ``MIN_XY`` refuses the placement (409, raised in its guard: nothing of it is kept)."""
    outside = [{"node_key": key, "axis": axis, "value": value, "minimum": MIN_XY}
               for key, point in positions.items() for axis, value in zip(("x", "y"), point) if value < MIN_XY]
    if outside:
        raise GraphApiError(409, "chat_cards_position_outside", {"flow_id": flow_id, "positions": outside})


LAYOUT_FIELDS = ("direction", "preference", "tidy", "wrap", "undo_id")


def parse_layout(body: Any) -> dict:
    """``layout``: ``direction`` (horizontal / vertical: this placement only, nothing saved) and ``preference``
    (horizontal / vertical / auto: saved as the account's preference once the placement is saved). The preference
    lays out this placement only where the account's preference would: after the request direction and the tidy
    Flow's own (``card_layout.resolve``).

    ``tidy`` (false: an untidy Flow is not tidied first), ``wrap`` (z / rieul: the line wraps at the viewed
    Canvas width in that shape) and ``undo_id`` (alone, with no card: puts back the positions a tidy moved)."""
    raw = body.get("layout") if isinstance(body, dict) else None
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _invalid("layout", "not_an_object")
    unknown = set(raw) - set(LAYOUT_FIELDS)
    if unknown:
        raise _invalid(f"layout.{sorted(unknown)[0]}", "unknown_field")
    if "direction" in raw and raw["direction"] not in card_layout.DIRECTIONS:
        raise _invalid("layout.direction", "not_one_of:" + ",".join(card_layout.DIRECTIONS))
    if "preference" in raw and raw["preference"] not in card_layout.PREFERENCES:
        raise _invalid("layout.preference", "not_one_of:" + ",".join(card_layout.PREFERENCES))
    if "tidy" in raw and not isinstance(raw["tidy"], bool):
        raise _invalid("layout.tidy", "not_a_boolean")
    if "wrap" in raw and raw["wrap"] not in card_tidy.WRAP_SHAPES:
        raise _invalid("layout.wrap", "not_one_of:" + ",".join(card_tidy.WRAP_SHAPES))
    if "undo_id" in raw and (not isinstance(raw["undo_id"], str) or not raw["undo_id"].strip()):
        raise _invalid("layout.undo_id", "not_an_undo_id")
    return {name: raw[name] for name in LAYOUT_FIELDS if name in raw}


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


def _drawn(flow_id: str, record: dict) -> dict:
    """Where the definition's cards are drawn now (``context.drawn_positions``: the same positions the context read
    judges its ``layout`` on)."""
    return graph_context.drawn_positions(flow_id, record)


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


def _plan(flow_id: str, user_id: Optional[str], wanted: dict) -> dict:
    """This placement's layout (``card_tidy.plan``, the same decision the context read reports). ``direction``: the
    request's ``layout.direction`` -> the tidy Flow's own (``card_tidy.judge``) -> the preference (the one the request
    saves, else the stored one; auto: the direction learned from the user's moves, else horizontal). Nothing decides
    it: 409 ``layout_preference_required`` before anything is saved.

    ``tidy`` -- an untidy Flow with arrows is tidied first in that direction unless ``layout.tidy`` is false
    (also when the judgement found no axis of its own, e.g. linked cards drawn on one point);
    ``step`` -- the gap along it (a tidy Flow's own, else the auto mode's learned one); ``wrap`` / ``lane`` -- a Flow
    that already wraps keeps its shape and its longest line, the auto mode (or ``layout.wrap``) wraps at the Canvas
    width the user last looked at (``card_tidy.lane_of``)."""
    record, _version = _definition(flow_id)
    edges = [(e["source"], e["target"]) for e in record.get("edges", [])]
    drawn = _drawn(flow_id, record)
    planned = card_tidy.plan(
        card_tidy.judge(edges, drawn), wanted.get("preference") or layout_preference(user_id),
        requested=wanted.get("direction"), wrap=wanted.get("wrap"), tidy=wanted.get("tidy", True),
        linked=card_tidy.linked(edges, drawn),
        samples=lambda: _memory("samples", user_id, default=[]), width=lambda: _memory("width", user_id),
        # no account to ask for (nor to save the answer in): horizontal
        fallback=None if user_id else card_layout.HORIZONTAL)
    if planned is None:
        raise GraphApiError(409, "layout_preference_required", {
            "flow_id": flow_id, "choices": list(card_layout.PREFERENCES), "next": LAYOUT_QUESTION})
    return planned


def _direction(flow_id: str, user_id: Optional[str], wanted: dict) -> str:
    """This placement's direction (``_plan``)."""
    return _plan(flow_id, user_id, wanted)["direction"]

def undo_layout(group: dict, user_id: Optional[str], body: dict, wanted: dict) -> dict:
    """``layout.undo_id`` (alone, ``cards`` empty or absent): the cards a tidy moved go back to where they were,
    once, in the Flow guard. Cards placed with that tidy stay. 404 ``layout_undo_unknown`` (not this Flow's), 409
    ``layout_undo_used``."""
    from flowgate.flow.graph.canvas.canvas import current_node_keys
    from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
    flow_id = group["group_id"]
    if set(body) - {"cards", "layout"} or body.get("cards") not in (None, []) or set(wanted) != {"undo_id"}:
        raise _invalid("layout.undo_id", "undo_alone")
    undo_id = wanted["undo_id"].strip()

    def restore() -> dict:
        graph_service.require_writable(flow_id)
        row = layout_memory.undo_row(flow_id, undo_id)
        if row is None:
            raise GraphApiError(404, "layout_undo_unknown", {"flow_id": flow_id, "undo_id": undo_id})
        if row["used"]:
            raise GraphApiError(409, "layout_undo_used", {"flow_id": flow_id, "undo_id": undo_id})
        keys = current_node_keys(flow_id)
        restored = {}
        for key, (x, y) in row["positions"].items():
            if key in keys:
                layout_store.save_position(flow_id, key, x, y, user_id)
                restored[key] = (x, y)
        layout_memory.mark_undo_used(undo_id)
        if restored:
            publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="layout",
                                   actor_user_id=user_id, origin_client_id=None, node_keys=sorted(restored))
        return restored

    restored = with_flow_guard(flow_id, restore)
    return {"flow_id": flow_id, "cards": [],
            "layout": {"undo_id": undo_id, "restored": {k: {"x": x, "y": y} for k, (x, y) in restored.items()}}}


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
    """the placing chat of each new work card (``card_role_store.chat_placed_cards``), recorded
    after the draft save committed. Only the work cards: the start card and the confirm card have no AI roles, so the
    chat card role API never needs them. A failed record is logged and the placement stands: the cards then have no
    owner and the chat role API refuses them (fail closed), the user's card settings screen still sets their AI."""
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


def _tidy_first(flow_id: str, user_id: Optional[str], record: dict, drawn: dict, new: set, plan: dict,
                info: dict) -> dict:
    """in the draft save's guard: the cards already there (not the new ones) tidied in the placement's
    direction (``card_tidy.tidy``: their arrows as they were before this placement). The positions the moved cards
    had are kept under a new undo id. Returns the moved cards' new positions."""
    keys = [n["node_key"] for n in record.get("nodes", []) if n["node_key"] in drawn and n["node_key"] not in new]
    key_set = set(keys)
    edges = [(e["source"], e["target"]) for e in record.get("edges", [])
             if e["source"] in key_set and e["target"] in key_set]
    goal = card_tidy.tidy(keys, edges, drawn, plan["direction"], plan["step"], plan["wrap"],
                          plan["lane"] or card_tidy.WRAP_COLUMNS)
    moved = {k: p for k, p in goal.items()
             if abs(p[0] - drawn[k][0]) >= 0.5 or abs(p[1] - drawn[k][1]) >= 0.5}
    if not moved:
        return {}
    require_inside(flow_id, moved)
    info["undo_id"] = layout_memory.save_undo(flow_id, user_id, {k: drawn[k] for k in moved})
    info["moved"] = sorted(moved)
    for key, (x, y) in moved.items():
        layout_store.save_position(flow_id, key, x, y, user_id)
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
    ``owner`` (``authz.owner``): the placing chat, recorded for each new work card."""
    flow_id = group["group_id"]
    wanted = parse_layout(body)
    if "undo_id" in wanted:
        return undo_layout(group, user_id, body, wanted)        # put a tidy back, nothing placed
    cards, after, want_gate = parse_place(body, locale)
    if cards and cards[0]["doc_type"] in ROOT_DOC_TYPES:
        from flowgate.interaction.chat.control import requirement
        # the asked preference is saved in the start card's own transaction, after its refusal checks
        return requirement.place(group, user_id, cards[0], _locale(locale),
                                 on_saved=lambda: _save_preference(user_id, wanted))
    links = topology.parse(body, len(cards))
    placement_roles.precheck(cards, user_id)
    _precheck_settings(cards, user_id)
    # the direction first (409 layout_preference_required places nothing); the asked preference is saved in
    # the draft save's guard (``after_save``), so a refused placement leaves it as it was. With the tidy
    # judgement, the gap and the line wrap (``_plan``).
    plan = _plan(flow_id, user_id, wanted)
    direction = plan["direction"]

    def ensure_start() -> Optional[str]:
        key = root_start.ensure_start_card(group, user_id, _locale(locale))
        if key is not None and key not in layout_store.positions(flow_id):
            _place_start_card(flow_id, key, direction, user_id)     # same guard as the start card
        return key

    laid_out: dict = {}
    tidied: dict = {}
    wrapped: dict = {}

    def guarded() -> tuple:
        # the start card, the cards and their positions are saved in one Flow guard, so a refused placement
        # (e.g. 409 ``chat_cards_position_outside``) keeps none of them.
        registered = registered_doc_types(group.get("project_id"))
        # the Flow's start card first, whatever the draft already holds (the one rule of
        # ``root_start``, also run when the root is registered); no edge is made to or from it here.
        # Explicit topology must not create a root before a rejected request.
        started = ensure_start() if links is None else None
        record, version = _definition(flow_id)
        saved_at = layout_store.positions(flow_id)
        drawn = _drawn(flow_id, record)
        rows = _run_rows(flow_id)
        protected = {k for k, r in rows.items() if r.get("status") in PROTECTED}
        # A definition still without any card: no single live root to start from (none, or ambiguous: 409).
        root = _root(flow_id) if not record.get("nodes") else None
        try:
            if links is not None:
                chosen = topology.choose(record, protected, after, want_gate, body.get("join"), root)
            else:
                chosen = placement.plan(record.get("nodes", []), record.get("edges", []), protected, after, want_gate,
                                        root_type=root["doc_type"] if root else None,
                                        root_keys=[doc_key(root["doc_id"])] if root else ())
        except placement.PlacementError as exc:
            status = 404 if exc.code == "chat_cards_anchor_unknown" else 409
            raise GraphApiError(status, exc.code, {"flow_id": flow_id, **exc.params}) from exc
        root_card = None
        if chosen.new_root is not None:
            root_card = {"label": ROOT_NAMES[chosen.new_root][_locale(locale)],
                         "palette_item_id": ROOT_PALETTE_IDS[chosen.new_root]}
        if links is None:
            draft = placement.draft_body(record, version, chosen, cards, GATE_LABELS[_locale(locale)], root_card)
        else:
            draft = topology.draft_body(record, version, chosen, cards, GATE_LABELS[_locale(locale)], root_card, links)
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
            # (``_wrap_plan``).
            keys = saved.get("key_map") or {}
            current = definition_store.draft(flow_id) or {"nodes": [], "edges": []}
            new, fixed = [], {}
            if chosen.new_root is not None:
                new.append(keys[placement.CLIENT_ROOT])
                fixed[keys[placement.CLIENT_ROOT]] = saved_at.get(doc_key(root["doc_id"]), card_layout.START)
            for i, card in enumerate(cards):
                new.append(keys[f"{placement.CLIENT_NODE}{i}"])
                if card.get("at") is not None:
                    fixed[keys[f"{placement.CLIENT_NODE}{i}"]] = card["at"]
            tail_gate = None
            if chosen.new_gate and placement.CLIENT_GATE in keys:
                new.append(keys[placement.CLIENT_GATE])
            elif chosen.before is not None and _tail_gate(current, chosen.before):
                if chosen.before not in saved_at:
                    new.append(chosen.before)
                else:
                    tail_gate = chosen.before   # saved where it was placed; a wrap moves it to the chain's end
            edges_now = [(e["source"], e["target"]) for e in current.get("edges", [])]
            base = dict(drawn)
            if plan["tidy"]:
                base.update(_tidy_first(flow_id, user_id, record, drawn, set(new), plan, tidied))
            planned = _wrap_plan(current, edges_now, base, new, plan, wrapped, tail_gate)
            if tail_gate is not None and tail_gate in planned:
                new.append(tail_gate)           # laid out (and saved) with the new cards it ends
            at = card_layout.positions(edges_now, base, new, direction, fixed, step=plan["step"], planned=planned)
            require_inside(flow_id, at)
            for key, (x, y) in base.items():
                if key not in saved_at and key not in at:
                    layout_store.save_position_if_absent(flow_id, key, x, y)
            for key, (x, y) in at.items():
                layout_store.save_position(flow_id, key, x, y, user_id)
            laid_out.update(at)
            # the cards placed at a computed position, for the auto mode to learn from the user's moves
            before_of: dict = {}
            for source, target in edges_now:
                before_of.setdefault(target, source)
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
                created = [node for node in current["nodes"] if node["node_key"] in issued]
                card_settings_ports.cards_created(group, user_id, created)
                _secure_scenarios(flow_id, user_id, created, _locale(locale))
            after_save(saved)
        return started, saved, record, root, chosen

    from flowgate.flow.graph.ports import card_settings_ports
    from flowgate.flow.graph.run import editing
    graph_service.require_writable(flow_id)
    started, saved, record, root, chosen = with_flow_guard(flow_id, guarded)
    key_map = saved.get("key_map") or {}
    placed = []
    for i, card in enumerate(cards):
        key = key_map[f"{placement.CLIENT_NODE}{i}"]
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
    work = [card for card in placed if card.get("node_type") != JOIN_NODE_TYPE]     # a join card has no AI roles
    _record_owner(flow_id, [card["node_key"] for card in work], owner)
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
    return {"flow_id": flow_id, "draft_version": saved.get("draft_version"),
            "after": key_map.get(chosen.anchor, chosen.anchor), "root": start_card,
            "cards": placed, "gate": gate, "defaults_used": defaults,
            "layout": {"direction": direction, "preference": wanted.get("preference") or layout_preference(user_id),
                       "positions": {key: {"x": x, "y": y} for key, (x, y) in laid_out.items()},
                       # the tidy judgement before this placement, the tidy it caused (undo_id puts it
                       # back) and the line wrap it followed
                       "judgement": plan["judged"].as_dict(), "tidied": sorted(tidied.get("moved", [])),
                       "undo_id": tidied.get("undo_id"), "wrap": wrapped.get("shape"),
                       **({"learned": {"direction": plan["learned"][0], "gap": plan["learned"][1]}}
                          if plan["learned"] else {})},
            **({"join": body.get("join")} if links is not None else {}),
            "next": NEXT_AFTER_PLACE + (" " + NEXT_DEFAULTS_USED if defaults else "")}


def parse_start(body: Any) -> bool:
    if body is None:
        return False
    if not isinstance(body, dict):
        raise _invalid("body", "not_an_object")
    unknown = set(body) - {"allow_instruction_ai", "expected_context"}
    if "expected_context" in body and not isinstance(body["expected_context"], dict):
        raise _invalid("expected_context", "not_an_object")
    if unknown:
        raise _invalid(sorted(unknown)[0], "unknown_field")
    allow = body.get("allow_instruction_ai", False)
    if not isinstance(allow, bool):
        raise _invalid("allow_instruction_ai", "not_a_boolean")
    return allow


def missing_instructions(flow_id: str, record: dict) -> list[str]:
    """Work cards still to run whose instruction line has no written body (the instruction AI would write one):
    TS starts from its scenario and has no instruction prerequisite."""
    rows = _run_rows(flow_id)
    out = []
    for node in record.get("nodes", []):
        if (node.get("node_type") != "document" or node.get("doc_type") not in WORK_TYPES
                or node.get("doc_type") == "TS"):
            continue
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


def start(group: dict, user_id: str, body: Any = None) -> dict:
    """Confirm the chat's draft (when there is one) and start / go on with the Flow's run in ``full`` mode."""
    flow_id = group["group_id"]
    allow = parse_start(body)
    from flowgate.flow.graph.run import editing
    with editing.acting_as(editing.AI):          # the confirmation and the adoption judge the AI's cards
        return _start(group, user_id, body, flow_id, allow)


def _start(group: dict, user_id: str, body: Any, flow_id: str, allow: bool) -> dict:
    draft = definition_store.draft(flow_id)
    latest = definition_store.latest_revision_no(flow_id)
    record = draft if draft is not None else (definition_store.revision(flow_id, latest) if latest else None)
    if record is None:
        raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": None})
    if not allow:
        missing = missing_instructions(flow_id, record)
        if missing:
            raise GraphApiError(409, "chat_run_instruction_missing", {"flow_id": flow_id, "node_keys": missing})
    expected = (body or {}).get("expected_context")
    if expected is not None:
        from flowgate.flow.graph.run.recovery import basis as recovery_basis
        recovery_basis.require_context(group, expected, expected.get("node_key"))
    confirmed = None
    if draft is not None:
        confirmed = confirm_service.confirm_revision(group, user_id, int(draft["draft_version"]), latest,
                                                     None)["revision_no"]
    if expected is not None:
        from flowgate.flow.graph.run.recovery.start import CheckedStart
        result = run_service.start_run(group, user_id, None, "full", None,
                                       recovery=CheckedStart(group, expected, confirmed))
    else:
        result = run_service.start_run(group, user_id, None, "full", None)
    view = _run_view(result.get("run"))
    waits = waiting(view)
    return {"flow_id": flow_id, "confirmed_revision_no": confirmed, "run": view, "waiting": waits,
            "next": (NEXT_WHEN_WAITING + " " + NEXT_AFTER_START) if waits else NEXT_AFTER_START}

