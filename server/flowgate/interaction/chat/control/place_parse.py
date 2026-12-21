"""Chat card control: parsing a place request (cards, join cards, positions) and its layout options.

Split out of ``service``; ``service`` re-exports every name defined here.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from flowgate.flow.graph.model.graph_model import JOIN_NODE_TYPE, LABEL_MAX_LEN
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.node_title_names import PALETTE_KEY_OF_DOC_TYPE, PALETTE_NAMES
from flowgate.flow.graph.engine.root_conversion_cards import ROOT_NAMES, ROOT_PALETTE_IDS
from flowgate.flow.graph.model import card_layout, card_tidy

from flowgate.interaction.chat.control import placement_roles, run_settings, topology

# every work card a person can still drop from the Designer palette: work, test, research and the four design cards.
# The work plan card (WP) is retired: a draft save refuses a new one (422 ``work_plan_retired``,
# ``graph_service.write_draft``), so a chat cannot place it either. R and B are placed alone through
# the start card path (``requirement``). Standalone confirm, [+] custom and apply (T2) are not chat-placeable.
WORK_TYPES = ("T", "TS", "N", "D", "P", "L", "DB")
# the start cards a chat places alone on an empty Flow: R requirement, B bug (the same rules).
ROOT_DOC_TYPES = ("R", "B")
MAX_CARDS = 5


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
