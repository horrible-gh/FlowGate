"""Card documents: every card placed on the Designer has its documents.

Reached from the Graph workflow only through ``card_document_ports`` (``integration`` registers
these functions). The write paths run inside the caller's Flow guard — a draft save
(``sync_draft``), a run step (``adopt_result``), an R↔B root conversion (``follow_root_conversion``)
— so the document rows and the line rows commit with it or not at all. Documents are made and
removed only through the existing v0.1 services (``document_access``).

- Placing a card creates an empty draft for each of its lines (``slots.card_slots``). A requirement
  card shows the Flow's existing root document instead of making a second root (two live roots
  would block the root binding); with no root yet its draft becomes the root.
- Removing a draft-only card deletes its own documents that are still drafts. A document that went
  further (submitted, reviewed, superseded) or that the card did not create is only unlinked: its line
  is gone and v0.1 removes the document only by a person's delete decision (``documents`` DELETE
  route). The Canvas still never draws the card's own document as a free
  document node: its card meta (``graph_card``) keeps the link the deleted line had. Lines are kept per
  card kind: a line a confirmed revision of the node shows stays, even when the draft removes or
  retypes the node — the revision view and its runs still show it; a retyped node gets the new
  kind's lines next to it and each view shows the lines of its own kind (``slots.lines_of``).
- A document a card line holds or held is drawn only inside its card, never as a free document node, whether
  the card is in the viewed definition or not: a card that ran keeps its lines through its confirmed revision,
  and a draft-only card a save removed leaves its own documents the card meta names, so when the card leaves
  the Graph its documents (a test card's scenario, a run's report, an approved instruction) must not stay on the
  Canvas as a free card nobody can discard or delete (``CardView.hidden_doc_ids``). The one exception is a root
  line the card only shows (not owned, ``slots.ROOT_TYPES``): the Flow's root stays on the Canvas without its card.
- A save first releases every line it frees (removed cards, retyped cards) and only then fills the
  missing lines, so the root a requirement card gets never depends on the order of the request's
  nodes; the root is decided on the documents and lines as they are at that card, so the cards of
  one save see what the cards before them made.
- A card whose kind the save does not change keeps its lines. The R↔B conversion of a root a card
  holds moves its line to the new id and kind, so the card keeps showing, owning and — when removed
  while still a draft — deleting it.
- The start card of a confirmed Flow holds the document the Flow is bound to, whatever kind the draft or the
  revisions give the card (a conversion changes the document, never the definition): no save releases that line,
  and none adds another root document next to it.
- A run result bound to a node takes the line of its type: the empty draft it replaces is
  superseded by the result, so the line, the Canvas and the supersede chain agree.
- Historical AI delegation lines and settings remain readable. New delegation lines are never
  created, and draft saves do not remove historical lines when the setting is retired.
- whether a card document is written is decided by its body, not by the document
  existing (``has_body``: a non-blank body after the front matter, the v0.1 approval's own rule). It is the
  one judgement of the v0.2 cards: the instruction stage of a card run (``card_settings``), the card
  completion's required outputs (``card_completion.outputs``, the earlier change T-3: the removed card approval's
  targets before) and the card document read all ask it.
- every line read (draft save, Canvas) carries whether its document is written
  (``has_body``, that same judgement) and the count of its document's review history as the v0.1 document read
  shows it — its AI reviews (``review_count``), its rejections (``rejection_count``) and its entries, a review and
  its rejection as one (``history_count``). ``node_keys_showing`` names the cards whose lines show a document (the
  card memos an AI working on that document reads). A person writes a line that has no document (``compose``; a node's result
  is registered through its dispatch token, so the result binder takes it).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Iterable, Optional

from flowgate.flow.card.documents import document_access as legacy
from flowgate.flow.card.documents import repository
from flowgate.flow.card.documents import slots as cs
from flowgate.flow.card.settings import repository as card_settings
from flowgate.infra.process.route_logging import forward_to_file_log

# A plain getLogger(__name__) propagates to a handler-less root: LogAssist attaches its file handler to its own logger,
# so the startup cleanup's per-document and per-Flow lines never reached logs/default.log. INFO and above go there.
_log = forward_to_file_log(logging.getLogger(__name__), logging.INFO)
_log.setLevel(logging.INFO)



# ── draft save ───────────────────────────────────────────────────────────────

def sync_draft(group: dict, user_id: Optional[str], nodes: list[dict], removed_keys: Iterable[str],
               registered: set[str], previous_nodes: Iterable[dict] = (), locale: Optional[str] = None
               ) -> dict[str, list[dict]]:
    """Bring the card lines in line with the saved draft; returns the lines of the draft's nodes.

    ``previous_nodes`` are the nodes of the draft (or, for a new draft, the revision) the save replaces.
    ``locale`` is the saving request's: the documents this save makes are titled in it.
    """
    flow_id = group["group_id"]
    if not repository.available():
        return {}
    before = {n["node_key"]: _kind(n) for n in previous_nodes}
    by_node = _rows_by_node(flow_id)
    for key in removed_keys:
        _dispose(flow_id, _released(flow_id, key, by_node.get(key, []), set()), user_id)
    for node in nodes:
        if before.get(node["node_key"]) == _kind(node):
            continue                            # an unchanged card keeps its lines
        wanted = {cs.slot_signature(s) for s in _slots(flow_id, node)}
        _dispose(flow_id, _released(flow_id, node["node_key"], by_node.get(node["node_key"], []), wanted), user_id)
    by_node = _rows_by_node(flow_id)            # every release is done before any line is filled
    bound = repository.bound_root(flow_id)
    for node in nodes:
        spec = _slots(flow_id, node)
        wanted = {cs.slot_signature(s) for s in spec}
        made = {r["slot"]: r["doc_id"] for r in by_node.get(node["node_key"], [])
                if _signature(r) in wanted or _is_bound_root(r, bound)}
        for ordinal, slot in enumerate(spec):
            if slot.slot in made:
                continue
            doc_id, owned = _line_document(group, node, slot, made, registered, user_id, locale)
            if doc_id is None:
                continue
            repository.insert(flow_id, node["node_key"], slot.slot, slot.doc_type, doc_id, owned, ordinal, user_id)
            made[slot.slot] = doc_id
    by_id = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
    stored = lines_by_node(flow_id, by_id, [n["node_key"] for n in nodes])
    omitted = _omitted_keys(flow_id)
    out = {n["node_key"]: _with_virtual_lines(n, cs.lines_of(n["node_type"], n.get("doc_type"),
                                                             stored.get(n["node_key"], [])), omitted, (cs.BRIEF,))
           for n in nodes}
    return {key: shown for key, shown in out.items() if shown}


def _slots(flow_id: str, node: dict) -> tuple:
    """Slots eligible for creation; historical delegation lines are read separately."""
    return cs.card_slots(node["node_type"], node.get("doc_type"), ai_delegation=False)


def _signature(row: dict) -> tuple:
    return row["slot"], row["doc_type"]


def _kind(node: dict) -> tuple:
    return node.get("node_type"), str(node.get("doc_type") or "").strip().upper()


def _rows_by_node(flow_id: str) -> dict[str, list[dict]]:
    by_node: dict[str, list[dict]] = {}
    for row in repository.rows(flow_id):
        by_node.setdefault(row["node_key"], []).append(row)
    return by_node


def _is_bound_root(row: dict, bound: Optional[tuple]) -> bool:
    """The line is the start card's and holds the document the confirmed Flow is bound to (``repository.bound_root``)."""
    return row["slot"] == cs.REQUIREMENT and (row["node_key"], row["doc_id"]) == bound


def _released(flow_id: str, node_key: str, rows: list[dict], wanted: set) -> list[dict]:
    """The node's lines the draft no longer uses and no confirmed revision of the node shows, without the line of the
    root the Flow is bound to."""
    stale = [r for r in rows if _signature(r) not in wanted and r["slot"] != cs.DELEGATION
             and not ((cs.SCENARIO, "TS") in wanted and _signature(r) == (cs.INSTRUCTION, "TS"))]
    if not stale:
        return []
    kept = {cs.slot_signature(s) for node_type, doc_type in repository.revision_kinds(flow_id, node_key)
            for s in cs.card_slots(node_type, doc_type, ai_delegation=True)}
    bound = repository.bound_root(flow_id)
    return [r for r in stale if _signature(r) not in kept and not _is_bound_root(r, bound)]


def instruction_omitted(flow_id: str, node_key: str, slot: str, doc_type: str) -> bool:
    """Omitted instruction with no required shared scenario document (TS keeps its document)."""
    return (slot == cs.INSTRUCTION and doc_type != "TS"
            and card_settings.values(flow_id, node_key).get("instruction") == "omit")


def _line_document(group: dict, node: dict, slot: cs.CardSlot, made: dict, registered: set[str],
                   user_id: Optional[str], locale: Optional[str] = None) -> tuple[Optional[str], bool]:
    """(document of a new line, whether the card owns it); (None, _) = the line stays empty. Only a document made
    here is titled (in ``locale``); a shown root or shared document keeps its own title."""
    # 0065 #33: preserve the slot, but do not create an omitted instruction draft.
    # TS also owns the scenario, so its shared document remains available.
    if instruction_omitted(group["group_id"], node["node_key"], slot.slot, slot.doc_type):
        return None, False
    if slot.slot == cs.BRIEF and cs.brief_omitted(card_settings.values(group["group_id"], node["node_key"])):
        return None, False
    if slot.slot == cs.SCENARIO and slot.doc_type == "TS":
        old = next((r for r in repository.rows(group["group_id"], [node["node_key"]])
                    if r["slot"] == cs.INSTRUCTION and r["doc_type"] == "TS"), None)
        if old:
            return old["doc_id"], bool(old["owned"])
    if slot.shares:
        return made.get(slot.shares), False
    if slot.doc_type not in registered:
        return None, False                      # the project has no such type: nothing to open
    if slot.doc_type in cs.ROOT_TYPES:
        root = _existing_root(group["group_id"], slot.doc_type)
        if root is not False:
            return root, False
    return legacy.create_document(group, node, slot, user_id, locale=locale), True


def _existing_root(flow_id: str, doc_type: str):
    """The Flow's live root the card shows; None = roots exist but none fits; False = no root.

    Read now, not once per save: a root an earlier card of the same save made counts, and every
    line the save releases is already gone, so one save never makes two roots nor misses a removed
    one, whatever the order of its nodes.
    """
    roots = [d for d in legacy.flow_documents(flow_id)
             if legacy.is_alive(d, flow_id) and str(d.get("type_code") or "").upper() in cs.ROOT_TYPES]
    if not roots:
        return False
    claimed = repository.doc_ids(flow_id)
    free = sorted(d["doc_id"] for d in roots
                  if str(d.get("type_code") or "").upper() == doc_type and d["doc_id"] not in claimed)
    return free[0] if len(free) == 1 else None


def disposed_documents(flow_id: str, removed_keys: Iterable[str]) -> list[str]:
    """The documents a draft save that removes the nodes ``removed_keys`` deletes with them:
    the release of those nodes and ``_dispose``, read only. A line a confirmed revision of the node shows stays, and
    so does its document; a document another line still holds stays too."""
    if not repository.available():
        return []
    by_node = _rows_by_node(flow_id)
    linked = {_line_id(r): r["doc_id"] for r in repository.rows(flow_id)}
    out: list[str] = []
    for key in removed_keys:                    # one release after another, as ``sync_draft`` does them
        rows = _released(flow_id, key, by_node.get(key, []), set())
        for row in rows:
            linked.pop(_line_id(row), None)
        still_linked = set(linked.values())
        for doc_id in dict.fromkeys(r["doc_id"] for r in rows if r["owned"]):
            if doc_id not in still_linked and doc_id not in out and cs.is_disposable_draft(legacy.document(doc_id)):
                out.append(doc_id)
    return out


def _line_id(row: dict) -> tuple:
    return row["node_key"], row["slot"], row["doc_type"]


def _dispose(flow_id: str, rows: list[dict], user_id: Optional[str]) -> None:
    """Unlink lines; the card's own documents that are still drafts are deleted with them."""
    for row in rows:
        repository.delete(flow_id, row["node_key"], row["slot"], row["doc_type"])
    still_linked = repository.doc_ids(flow_id)
    for doc_id in dict.fromkeys(r["doc_id"] for r in rows if r["owned"]):
        doc = legacy.document(doc_id)
        if doc_id not in still_linked and cs.is_disposable_draft(doc) and not _retired_tr2(doc):
            legacy.delete_document(doc_id, user_id)


def _retired_tr2(doc) -> bool:
    """an existing TR2 is kept (read-only); unlinking its line does not delete it."""
    from flowgate.delivery.report.tr2 import retirement  # noqa: PLC0415
    return retirement.is_retired_report(doc)


# ── AI delegation setting ──────────────────────────────────────────────

def set_delegation(group: dict, node: dict, on: bool, user_id: Optional[str], registered: set[str],
                   locale: Optional[str] = None) -> None:
    """Compatibility entry point: retirement never creates or disposes historical lines."""
    return


# ── R↔B root conversion ──────────────────────────────────────────────────────

def follow_root_conversion(flow_id: str, old_doc_id: str, converted: dict) -> list[str]:
    """The converter gave a root a new id and kind (``documents.root_conversion``, inside the same Flow
    guard): the lines holding it follow — id, line kind (R/B) — and keep their ownership. A line of the
    new kind the node already has keeps its kind and only takes the new id. Returns the node keys whose
    requirement line now holds the converted root (their draft cards follow it)."""
    if not repository.available():
        return []
    new_id, new_type = converted["doc_id"], str(converted.get("type_code") or "").upper()
    rows = repository.rows(flow_id)
    taken = {(r["node_key"], r["slot"], r["doc_type"]) for r in rows}
    holders: list[str] = []
    for row in rows:
        if row["doc_id"] != old_doc_id:
            continue
        doc_type = row["doc_type"]
        if doc_type in cs.ROOT_TYPES and new_type in cs.ROOT_TYPES and (row["node_key"], row["slot"], new_type) not in taken:
            doc_type = new_type
        repository.retarget(flow_id, row["node_key"], row["slot"], row["doc_type"], doc_type, new_id)
        if row["slot"] == cs.REQUIREMENT:
            holders.append(row["node_key"])
    return list(dict.fromkeys(holders))


# ── run results ──────────────────────────────────────────────────────────────

def adopt_result(flow_id: str, node_key: str, doc_id: Optional[str]) -> None:
    """A document bound to a node (run result / its revision) takes the line of its type.

    The document the line held is superseded by the new one when the card made it (its empty draft) or — the earlier change
    (NR) — when an invalidated attempt of this node registered it (``legacy.invalidated_documents``: a Time
    Machine rewind, a Stop, a lost lease): the earlier result a rework replaces is the card's history, not a live document
    of no line that the Canvas would draw as a free card. A person's own document, a shared root line and the document
    of a live attempt are only rebound, as before. Then the node's earlier results such a rework left on no line before
    this rule (``settle_displaced``) are superseded by what the line shows now."""
    if not doc_id or not repository.available():
        return
    doc = legacy.document(doc_id)
    if doc is None:
        return
    doc_type = str(doc.get("type_code") or "").upper()
    replaced: list[str] = []
    stale: Optional[set[str]] = None
    for row in repository.rows(flow_id, [node_key]):
        if row["doc_type"] != doc_type or row["doc_id"] == doc_id:
            continue
        repository.rebind(flow_id, node_key, row["slot"], row["doc_type"], doc_id)
        if row["owned"]:
            replaced.append(row["doc_id"])
            continue
        if row["doc_type"] in cs.ROOT_TYPES:
            continue                                # a root the card shows is never a result it replaces
        if stale is None:
            stale = legacy.invalidated_documents(flow_id, node_key)
        if row["doc_id"] in stale:
            replaced.append(row["doc_id"])
    for old_id in dict.fromkeys(replaced):
        _supersede_once(old_id, doc_id)
    settle_displaced(flow_id, node_key, stale)


def _supersede_once(old_id: str, new_id: str) -> bool:
    old = legacy.document(old_id)
    if old and not old.get("superseded_by") and old.get("status") != legacy.CANCELLED_STATUS:
        legacy.supersede(old_id, new_id)
        return True
    return False


def retire_replaced_draft(old_id: Optional[str], new_id: str) -> bool:
    """A line the card owns took a fresh document without a run result (an explicit retry / restart allocates a new
    report): the card's own document it held is superseded by the new one, as ``adopt_result`` does for the draft a
    result replaces. Left alive on no line, the Canvas would draw it as a free card nobody can delete or discard.
    Nothing is deleted; idempotent."""
    if not old_id or old_id == new_id:
        return False
    return _supersede_once(old_id, new_id)


def settle_displaced(flow_id: str, node_key: str, stale: Optional[set[str]] = None) -> list[str]:
    """the repair of an earlier result a rework displaced before ``adopt_result`` superseded
    such documents — a document an invalidated attempt of the node registered (``legacy.invalidated_documents``) that
    is still alive (not superseded, not cancelled) yet on no line of the Flow, while the node's line of its type shows
    another live document: it is superseded by that document, so it leaves the free documents as the history of the
    line. Nothing is deleted or made; a document on any line, a root, a person's document (no invalidated attempt
    registered it) and a type the node has no line of stay as they are. Idempotent; returns the superseded ids."""
    if not repository.available():
        return []
    rows = [r for r in repository.rows(flow_id, [node_key]) if r["doc_type"] not in cs.ROOT_TYPES]
    if not rows:
        return []
    stale = legacy.invalidated_documents(flow_id, node_key) if stale is None else stale
    if not stale:
        return []
    linked = repository.doc_ids(flow_id)
    docs = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
    shown_by_type: dict[str, str] = {}
    for row, shown in _shown_rows(flow_id, docs, [node_key]):
        if shown and row["doc_type"] not in shown_by_type and row["doc_type"] not in cs.ROOT_TYPES:
            shown_by_type[row["doc_type"]] = shown["doc_id"]
    done: list[str] = []
    for old_id in sorted(stale):
        old = docs.get(old_id)
        if old is None or old_id in linked or not legacy.is_alive(old, flow_id):
            continue
        new_id = shown_by_type.get(str(old.get("type_code") or "").upper())
        if new_id and new_id != old_id and _supersede_once(old_id, new_id):
            done.append(old_id)
    return done


def orphan_drafts(flow_id: str) -> list[tuple[str, str]]:
    """``(old, new)`` for each blank report draft a card made (``meta.graph_card``) that a retry / restart
    before ``retire_replaced_draft`` left alive on no line, while that card's line of its slot and type shows another
    live document (``new``). Roots, a person's document and a document any line holds or shows (the live end of its
    supersede chain, e.g. another card's line whose stored document was superseded by this draft) are never listed.
    Read only."""
    if not repository.available():
        return []
    docs = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
    shown_rows = _shown_rows(flow_id, docs)
    linked = {row["doc_id"] for row, _end in shown_rows} | {end["doc_id"] for _row, end in shown_rows if end}
    shown = {(row["node_key"], row["slot"], row["doc_type"]): end["doc_id"] for row, end in shown_rows if end}
    out: list[tuple[str, str]] = []
    for doc_id, doc in sorted(docs.items()):
        origin = _card_origin(doc)
        doc_type = str(doc.get("type_code") or "").upper()
        if origin is None or origin[1] != cs.REPORT or doc_type in cs.ROOT_TYPES or doc_id in linked:
            continue
        new_id = shown.get((origin[0], origin[1], doc_type))
        if new_id and new_id != doc_id and legacy.is_alive(doc, flow_id) and _blank(doc):
            out.append((doc_id, new_id))
    return out


def retire_orphan_drafts(flow_id: str) -> list[tuple[str, str]]:
    """Inside the Flow guard: ``orphan_drafts`` superseded by the document the line shows. Nothing is deleted;
    idempotent (a superseded document is no longer alive)."""
    done = [(old, new) for old, new in orphan_drafts(flow_id) if _supersede_once(old, new)]
    for old, new in done:
        _log.info("[orphan_draft] %s: %s superseded by %s", flow_id, old, new)
    return done


def retire_orphan_drafts_all(failed: Optional[list[str]] = None) -> list[tuple[str, str]]:
    """Startup, once: ``retire_orphan_drafts`` for every Flow with card lines; only a Flow that has such a draft takes
    its Flow guard. A Flow that fails is logged, appended to ``failed`` (the startup summary names it) and skipped."""
    if not repository.available():
        return []
    done: list[tuple[str, str]] = []
    for flow_id in repository.flow_ids():
        try:
            if orphan_drafts(flow_id):
                done += legacy.with_flow_guard(flow_id, lambda: retire_orphan_drafts(flow_id))
        except Exception as exc:  # noqa: BLE001 - one Flow never stops the others
            _log.warning("[orphan_draft] %s: startup cleanup failed: %s: %s", flow_id, type(exc).__name__, exc)
            if failed is not None:
                failed.append(flow_id)
    return done


def _card_origin(doc: dict) -> Optional[tuple[str, str]]:
    """``(node_key, slot)`` of the card that made ``doc`` empty, or None when its meta does not say so."""
    meta = doc.get("meta")
    try:
        meta = json.loads(meta) if isinstance(meta, str) else meta
    except ValueError:
        return None
    card = (meta or {}).get("graph_card") if isinstance(meta, dict) else None
    if not isinstance(card, dict) or card.get("created_empty") is False:
        return None
    node_key, slot = card.get("node_key"), card.get("slot")
    return (node_key, slot) if isinstance(node_key, str) and isinstance(slot, str) else None


def _blank(doc: dict) -> bool:
    """Readable and without a body (``approvable_body``); an unreadable file is never judged blank."""
    return legacy.line_body_facts(doc)[1] == "readable" and not legacy.approvable_body(doc)


# ── reads ────────────────────────────────────────────────────────────────────

def _shown_rows(flow_id: str, docs_by_id: dict, node_keys: Optional[Iterable[str]] = None) -> list[tuple]:
    """``(row, shown)`` per stored line: its live document (the end of its supersede chain), or None."""
    shown_rows = []
    for row in repository.rows(flow_id, node_keys):
        doc = docs_by_id.get(row["doc_id"])
        end = legacy.live_end(flow_id, doc, docs_by_id)[0] if doc else None
        shown_rows.append((row, end or (doc if doc and legacy.is_alive(doc, flow_id) else None)))
    return shown_rows


def lines_by_node(flow_id: str, docs_by_id: dict, node_keys: Optional[Iterable[str]] = None) -> dict[str, list[dict]]:
    """``node_key -> [line]`` with each line's live document (the end of its supersede chain), whether it is
    written (``has_body``) and its review history counts (0 without a document)."""
    omitted = _omitted_keys(flow_id)
    shown_rows = _shown_rows(flow_id, docs_by_id, node_keys)
    reviews = legacy.review_counts([shown["doc_id"] for _row, shown in shown_rows if shown])
    out: dict[str, list[dict]] = {}
    for row, shown in shown_rows:
        if row["slot"] == cs.INSTRUCTION and row["doc_type"] == "TS":
            continue  # Preserve historical storage, but never expose the retired TS line.
        review_count = reviews.get(shown["doc_id"], 0) if shown else 0
        rejection_count = legacy.rejection_count(shown)
        written, body_state = legacy.line_body_facts(shown)
        from flowgate.flow.card.documents import decision_repository
        decision = decision_repository.projection(flow_id, row["node_key"], row["slot"], shown)
        out.setdefault(row["node_key"], []).append({
            "slot": row["slot"], "doc_type": row["doc_type"], "author": cs.author_of(row["slot"], row["doc_type"]),
            "doc_id": shown["doc_id"] if shown else None,
            "title": (shown or {}).get("title"), "status": (shown or {}).get("status"),
            "doc_review_status": (shown or {}).get("doc_review_status"),
            "has_body": written, "body_state": body_state,
            "instruction_omitted": omitted(row["node_key"], test_card=_test_card_row(row)),
            "review_count": review_count, "rejection_count": rejection_count,
            "history_count": legacy.history_count(shown, review_count),
            **decision,
        })
    return out


def _omitted_keys(flow_id: str):
    """``(node_key, test_card) -> bool``: a test card's brief is omitted unless saved ``use`` for the brief
    (``slots.brief_omitted``); other cards' instruction only when stored ``omit``."""
    omit = card_settings.keys_with(flow_id, "instruction", "omit")
    use = card_settings.keys_with(flow_id, "instruction", "use") & card_settings.keys_with(flow_id, cs.BRIEF_SETTING, True)
    return lambda key, test_card=False: key not in use if test_card else key in omit


def _test_card_row(row: dict) -> bool:
    return row["slot"] == cs.BRIEF or row["doc_type"] in ("TS", "TSR")


_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n.*?^---[ \t]*(?:\r?\n|\Z)", re.S | re.M)


def brief_text(flow_id: str, node: Optional[dict]) -> Optional[str]:
    """The written brief of a test card (body after its front matter), else None: not a test card, omitted, no
    document, unreadable or blank."""
    if not node or not cs.is_test_card(node.get("node_type"), node.get("doc_type")) or not repository.available():
        return None
    if cs.brief_omitted(card_settings.values(flow_id, node["node_key"])):
        return None
    return brief_line_state(flow_id, node)["body"] or None


def brief_line_state(flow_id: str, node: dict) -> dict:
    """``{document, readable, body}`` of a test card's brief line whether or not the brief is omitted: its live
    document (None: no document), whether its body could be read, and that body after its front matter ("" blank)."""
    out = {"document": None, "readable": False, "body": ""}
    if not node or not cs.is_test_card(node.get("node_type"), node.get("doc_type")) or not repository.available():
        return out
    line = line_document(flow_id, node["node_key"], cs.BRIEF, node.get("node_type"), node.get("doc_type"))
    doc = (line or {}).get("document")
    if doc is None:
        return out
    out["document"] = doc
    from flowgate.infra.storage.body import body_read_state   # noqa: PLC0415 - storage on use
    try:
        state, text = body_read_state(doc)
    except (OSError, UnicodeError):
        return out
    if state != "readable":
        return out
    out["readable"] = True
    out["body"] = _FRONT_MATTER.sub("", text or "", count=1).strip()
    return out


def node_keys_showing(flow_id: str, doc_id: Optional[str]) -> list[str]:
    """The cards (node keys) whose lines hold ``doc_id`` or show it as their live document."""
    if not doc_id or not repository.available():
        return []
    rows = repository.rows(flow_id)
    keys = [r["node_key"] for r in rows if r["doc_id"] == doc_id]
    if any(r["doc_id"] != doc_id for r in rows):
        docs = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
        for row in rows:
            doc = docs.get(row["doc_id"])
            end = legacy.live_end(flow_id, doc, docs)[0] if doc else None
            if end is not None and end["doc_id"] == doc_id:
                keys.append(row["node_key"])
    return list(dict.fromkeys(keys))


def card_line_doc_ids(flow_id: str, node_key: Optional[str], doc_id: Optional[str]) -> list[str]:
    """``card_document_ports.card_line_doc_ids`` handler: the documents the lines of the
    card ``node_key`` show -- or, for an AI working on one document (a Q&A answer), of the cards whose lines show
    ``doc_id`` (``node_keys_showing``, the cards the memo section reads) -- card by card in line order. The same
    live documents the line read shows (``lines_by_node``); no body is read here."""
    if not repository.available():
        return []
    keys = [node_key] if node_key else node_keys_showing(flow_id, doc_id)
    if not keys:
        return []
    docs = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
    by_node: dict[str, list[str]] = {}
    for row, shown in _shown_rows(flow_id, docs, keys):
        if shown:
            by_node.setdefault(row["node_key"], []).append(shown["doc_id"])
    return [shown_id for key in keys for shown_id in by_node.get(key, [])]


def has_body(doc: Optional[dict]) -> bool:
    """``doc`` (its ``documents`` row) is written: its file holds a non-blank body after the front matter.

    A line's untouched draft (the front matter a card writes on placement) and a document without a readable
    file are not. The rule is the v0.1 approval's own (``document_access.approvable_body``), so a document
    judged written is never refused by an approval as empty."""
    return bool(doc) and legacy.approvable_body(doc)


def line_document(flow_id: str, node_key: str, slot: str, node_type: Optional[str],
                  doc_type: Optional[str]) -> Optional[dict]:
    """The node's ``slot`` line of the kind ``node_type`` / ``doc_type`` gives it, with its live document
    (``doc_id`` and its row ``document``, both None when the line has none left), or None when the card has
    no such line."""
    docs = {d["doc_id"]: d for d in legacy.flow_documents(flow_id) if d.get("doc_id")}
    stored = lines_by_node(flow_id, docs, [node_key]).get(node_key, [])
    line = next((line for line in cs.lines_of(node_type, doc_type, stored) if line["slot"] == slot), None)
    return {**line, "document": docs.get(line["doc_id"]) if line["doc_id"] else None} if line else None


class CardView:
    """The Canvas read of one request: each node's lines of the kind the viewed definition gives it,
    and the documents never drawn as free document nodes (``hidden_doc_ids``): every document a stored line of any
    card holds and the live document each such line shows, and every document a card made (its card meta) with the
    live end of its supersede chain -- whether or not that card is in the viewed definition, and also once a save
    deleted the line -- except a root line the card only shows (not owned, ``slots.ROOT_TYPES``)."""

    def __init__(self, flow_id: str, docs_by_id: dict):
        available = repository.available()
        self._lines = lines_by_node(flow_id, docs_by_id) if available else {}
        self._omitted = _omitted_keys(flow_id)
        self.hidden_doc_ids = (_inside_cards(flow_id, repository.rows(flow_id), self._lines, docs_by_id)
                               if available else frozenset())

    def lines_for(self, node: dict) -> list:
        shown = cs.lines_of(node.get("node_type"), node.get("doc_type"), self._lines.get(node.get("node_key")) or [])
        # Missing instruction documents still have a virtual slot, including after use is restored.
        return _with_virtual_lines(node, shown, self._omitted, (cs.INSTRUCTION, cs.BRIEF))


def _inside_cards(flow_id: str, rows: list[dict], lines: dict[str, list[dict]], docs_by_id: dict) -> frozenset:
    """The documents the Canvas draws only inside cards: the stored document of every line (``rows``) and the live
    document each line shows (``lines``, the ``lines_by_node`` read), of every card -- one a definition no longer
    has too. A line a save released (a removed or retyped draft-only card) has no row left, but the document the
    card made for it still names the card in its meta (``_made_by_card``): it and the live end of its supersede chain
    stay inside the card as well. A root line the card did not create only shows the Flow's root, which stays on the
    Canvas on its own -- also when the root's meta names the card that once made it."""
    held = {row["doc_id"] for row in rows if row["owned"] or row["doc_type"] not in cs.ROOT_TYPES}
    shown = {line["doc_id"] for node_lines in lines.values() for line in node_lines
             if line.get("doc_id") and line.get("doc_type") not in cs.ROOT_TYPES}
    made = {kept for doc_id, doc in docs_by_id.items() if _made_by_card(doc)
            for kept in _with_live_end(flow_id, doc_id, docs_by_id)}
    only_shown = {kept for row in rows if not row["owned"] and row["doc_type"] in cs.ROOT_TYPES
                  for kept in _with_live_end(flow_id, row["doc_id"], docs_by_id)}
    return frozenset(held | shown | (made - only_shown))


def _with_live_end(flow_id: str, doc_id: str, docs_by_id: dict) -> set[str]:
    """``doc_id`` and, when it was superseded, the live end of its supersede chain."""
    doc = docs_by_id.get(doc_id)
    end = legacy.live_end(flow_id, doc, docs_by_id)[0] if doc and doc.get("superseded_by") else None
    return {doc_id, end["doc_id"]} if end else {doc_id}


def _made_by_card(doc: Optional[dict]) -> bool:
    """``doc`` was made by a card for one of its lines: its meta names the card (``graph_card.node_key``, written by
    ``document_access.create_document`` and kept by a succession conversion), whatever became of that line."""
    meta = (doc or {}).get("meta")
    try:
        meta = json.loads(meta) if isinstance(meta, str) else meta
    except ValueError:
        return False
    card = meta.get("graph_card") if isinstance(meta, dict) else None
    return isinstance(card, dict) and isinstance(card.get("node_key"), str)


def _with_virtual_lines(node: dict, shown: list, omitted, slot_keys: tuple) -> list:
    """``shown`` with an empty line for each of ``slot_keys`` the card has but holds no document for."""
    signatures = {(line["slot"], line["doc_type"]) for line in shown}
    test_card = cs.is_test_card(node.get("node_type"), node.get("doc_type"))
    for slot in cs.card_slots(node.get("node_type"), node.get("doc_type")):
        if slot.slot in slot_keys and cs.slot_signature(slot) not in signatures:
            shown.insert(0, {"slot": slot.slot, "doc_type": slot.doc_type, "author": slot.author,
                             "doc_id": None, "title": None, "status": None, "doc_review_status": None,
                             "has_body": False, "body_state": None,
                             "instruction_omitted": omitted(node.get("node_key"), test_card=test_card)})
    return shown
