"""The card a document belongs to: the ``card`` block of document reads (group list, meta, outline).

A Flow's documents are the lines of its cards (``graph_node_documents``: requirement, instruction, report, ...).
Given a doc_id this answers which card holds it: ``node_key``, ``card_ref`` (the ``F77-12`` forms, ``card_ids``),
``card_name`` (``F77-12(card title)``, how AI text names the card, ``display_names.card_name``) and ``slot`` (the
line it is). A document no card holds (a conversation CH, a v0.1 document) has no card: None.

* One document, one card: a document several cards hold (a shared root) is answered by the card owning the line
  (``owned``), then the lowest card number, then the line's slot rank, then the node key.
* The card title is the one the run summary names a card by (``graph.run.command_result``): its title state
  (``graph_node_title_states``), else its label (the draft node, else the latest confirmed revision's), else its
  kind (doc_type), else its node key.
* A read never writes, except that a Flow nobody numbered since card numbers came is numbered once
  (``card_numbers.ensure_flow``, as the display id lookup does). A card still without a number keeps its
  ``node_key`` and ``slot`` with ``card_ref`` / ``card_name`` null.
* ``group_document_cards`` answers a whole Flow (or a page of its documents) in a fixed number of statements,
  never one lookup per document.

Nothing here imports the Graph package; it reads the Graph tables it needs directly, like ``card_numbers``.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

from flowgate.ai.prompt import display_names
from flowgate.flow.card.identity import card_ids, card_numbers

LINES_TABLE = "graph_node_documents"
TITLE_TABLE = "graph_node_title_states"
_NO_NUMBER = float("inf")

_d = tables.documents.c
_gnd = tables.graph_node_documents.c
_title = tables.graph_node_title_states.c
_revision = tables.graph_revision_nodes.c
_draft = tables.graph_draft_nodes.c


def _available() -> bool:
    return get_store().table_exists(LINES_TABLE)


def _group_of(doc_id: str) -> Optional[str]:
    row = get_store()._fetch_one(sa.select(_d.group_id).where(_d.doc_id == doc_id))
    return row["group_id"] if row else None


def _lines(flow_id: str, doc_ids: Optional[list[str]]) -> list[dict]:
    query = sa.select(_gnd.node_key, _gnd.slot, _gnd.doc_id, _gnd.owned).where(_gnd.group_id == flow_id)
    if doc_ids is not None:
        query = query.where(_gnd.doc_id.in_(doc_ids))
    return [dict(r) for r in get_store()._fetch_all(query) or []]


def _pick(lines: list[dict], numbers: dict[str, int]) -> dict[str, dict]:
    """``doc_id -> line`` of the one card that answers for each document (see the module note)."""
    best: dict[str, tuple] = {}
    for line in lines:
        rank = (0 if int(line.get("owned") or 0) else 1,
                numbers.get(line["node_key"], _NO_NUMBER),
                card_numbers.SLOT_RANK.get(line["slot"], len(card_numbers.SLOT_RANK)),
                line["node_key"])
        current = best.get(line["doc_id"])
        if current is None or rank < current[0]:
            best[line["doc_id"]] = (rank, line)
    return {doc_id: line for doc_id, (_rank, line) in best.items()}


def _numbers(flow_id: str, node_keys: set[str]) -> dict[str, int]:
    """The Flow's card numbers; a Flow never numbered is numbered once first (no write when it has been)."""
    known = card_numbers.numbers(flow_id)
    if node_keys - set(known) and card_numbers.available():
        card_numbers.ensure_flow(flow_id)
        known = card_numbers.numbers(flow_id)
    return known


def card_titles(flow_id: str, node_keys: Iterable[str]) -> dict[str, str]:
    """``node_key -> card title`` (title state, else label, else kind, else the node key) for ``node_keys``."""
    wanted = {key for key in node_keys if key}
    if not wanted:
        return {}
    store = get_store()
    states: dict[str, str] = {}
    if store.table_exists(TITLE_TABLE):
        for r in store._fetch_all(
                sa.select(_title.node_key, _title.title).where(_title.group_id == flow_id)) or []:
            if r["node_key"] in wanted and r["title"]:
                states[r["node_key"]] = r["title"]
    nodes: dict[str, dict] = {}
    if store.table_exists("graph_revision_nodes"):
        latest = sa.select(sa.func.max(_revision.revision_no)).where(_revision.group_id == flow_id).scalar_subquery()
        for r in store._fetch_all(
                sa.select(_revision.node_key, _revision.label, _revision.doc_type)
                .where(_revision.group_id == flow_id, _revision.revision_no == latest)) or []:
            nodes[r["node_key"]] = dict(r)
    if store.table_exists("graph_draft_nodes"):
        for r in store._fetch_all(
                sa.select(_draft.node_key, _draft.label, _draft.doc_type).where(_draft.group_id == flow_id)) or []:
            nodes[r["node_key"]] = dict(r)            # the draft is the latest word on a label
    out = {}
    for key in wanted:
        node = nodes.get(key) or {}
        out[key] = states.get(key) or node.get("label") or node.get("doc_type") or key
    return out


def _block(flow_id: str, line: dict, numbers: dict[str, int], titles: dict[str, str]) -> dict:
    ref = card_ids.card_ref(flow_id, numbers.get(line["node_key"]))
    return {"card_ref": ref, "card_name": display_names.card_name(ref, titles.get(line["node_key"])),
            "slot": line["slot"], "node_key": line["node_key"]}


def group_document_cards(flow_id: Optional[str], doc_ids: Optional[Iterable[str]] = None) -> dict[str, dict]:
    """``doc_id -> card block`` for the Flow's documents a card holds (all of them, or only ``doc_ids``);
    a document missing from the answer has no card. One group lookup, not one per document."""
    if not flow_id or not _available():
        return {}
    wanted = None if doc_ids is None else sorted({d for d in doc_ids if d})
    if wanted is not None and not wanted:
        return {}
    lines = _lines(flow_id, wanted)
    if not lines:
        return {}
    numbers = _numbers(flow_id, {line["node_key"] for line in lines})
    picked = _pick(lines, numbers)
    titles = card_titles(flow_id, {line["node_key"] for line in picked.values()})
    return {doc_id: _block(flow_id, line, numbers, titles) for doc_id, line in picked.items()}


def document_card(doc_id: Optional[str], flow_id: Optional[str] = None) -> Optional[dict]:
    """The card block of one document (``card_ref``, ``card_name``, ``slot``, ``node_key``), or None when no card
    holds it. ``flow_id`` is the document's group (read from the document when omitted)."""
    if not doc_id or not _available():
        return None
    flow_id = flow_id or _group_of(doc_id)
    return group_document_cards(flow_id, [doc_id]).get(doc_id)
