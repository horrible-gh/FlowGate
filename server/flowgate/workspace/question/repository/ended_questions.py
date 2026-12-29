"""Unanswered questions that ended because their card was started again.

One judgment for every reader: the open-question list (notifications, dashboard) and a card's question mark leave these
questions out; the Q&A tree of a document (the card's Q&A tab) and what an AI reads of a document's Q&A mark them
(``ended``).

A question ends when all of this is on record:

- it has no answer;
- it came from an attempt that was invalidated: every attempt the asking AI run worked for, or -- for a person's
  question -- the attempt that last wrote the document it hangs on, once no card line shows that document any more
  (a card started again keeps showing the earlier report until its new one takes the line);
- the card has a later attempt, in this run or in a later run of the same Flow.

An attempt replaced for a ``KEPT_DOCUMENT_REASONS`` reason hands its documents to the new attempt: the questions on
those stay open. Whatever is not on record (an AI run no attempt is known for, a document no card wrote) ends nothing:
a question shown once too often costs less than one that is lost. Nothing is written here.
"""
from __future__ import annotations

import json
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

# The invalidation reasons that leave the attempt's documents to the attempt that follows it
# (``flow.graph.store.run_store.KEPT_DOCUMENT_REASONS``, which this package does not import; a test holds them equal).
KEPT_DOCUMENT_REASONS = ("stage_reinterpret", "report_rerun", "approved_instruction")
# A rejection's invalidation reason starts so; the documents it preserved are recorded as recovery items.
_REJECTION_PREFIX = "document_rejected:"
# With more documents than this the event read is narrowed by the Flows alone (one LIKE per document otherwise).
_NAMED_DOCUMENTS = 200

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_m = tables.graph_run_token_map.c
_exec = tables.graph_attempt_runs.c
_lines = tables.graph_node_documents.c
_i = tables.graph_document_recovery_items.c
_t = tables.tokens.c
_w = tables.workflow_events.c
_d = tables.documents.c
_q = tables.questions.c
_qi = tables.question_items.c


def ended_item_ids(items: Iterable[dict]) -> set[int]:
    """The ids of the ended ones among unanswered questions. Each item: ``item_id``, ``doc_id``, ``group_id`` (the
    document's Flow), ``asker_kind`` and ``asker_ai_run_id``. A fixed number of statements, however many items."""
    items = [item for item in items if item.get("group_id")]
    replaced = _replaced_attempts({item["group_id"] for item in items})
    if not replaced:
        return set()
    flows = {attempt["group_id"] for attempt in replaced.values()}
    items = [item for item in items if item["group_id"] in flows]
    asked_for = _attempts_of_ai_runs(flows, {_asker_run(item) for item in items} - {None})
    ended: set[int] = set()
    by_document: list[tuple[dict, Optional[dict]]] = []     # (question, the kept attempt that asked it)
    for item in items:
        attempts = asked_for.get(_asker_run(item))
        if not attempts:
            if item.get("asker_kind") != "ai":
                by_document.append((item, None))
        elif all(attempt_id in replaced for attempt_id in attempts):
            kept = [replaced[a] for a in attempts if replaced[a]["invalidated_reason"] in KEPT_DOCUMENT_REASONS]
            if kept:
                by_document.append((item, kept[0]))
            else:
                ended.add(item["item_id"])
    if by_document:
        doc_ids = {item["doc_id"] for item, _kept in by_document}
        writers = _last_writers(flows, doc_ids)
        listed = _card_lines(flows, doc_ids)
        left = _left_behind(writers, replaced, listed)
        for item, kept in by_document:
            doc_id = item["doc_id"]
            if doc_id in left:
                ended.add(item["item_id"])
            elif kept is not None:
                written_by = writers.get(doc_id)
                of_card = ((item["group_id"], kept["node_key"], doc_id) in listed
                           or (written_by is not None and written_by["node_key"] == kept["node_key"]))
                if not of_card:
                    ended.add(item["item_id"])
    return ended


def ended_items_of_document(doc_id: str, items: Iterable[dict]) -> set[int]:
    """``ended_item_ids`` of one document's ``question_items`` rows, answered ones left out."""
    waiting = [item for item in items if not item.get("answer_count")]
    if not waiting:
        return set()
    row = get_store()._fetch_one(sa.select(_d.group_id).where(_d.doc_id == doc_id)) or {}
    return ended_item_ids({"item_id": item["id"], "doc_id": doc_id, "group_id": row.get("group_id"),
                           "asker_kind": item.get("asker_kind"), "asker_ai_run_id": item.get("asker_ai_run_id")}
                          for item in waiting)


def unanswered_of_flow(group_id: str) -> list[dict]:
    """Every unanswered question on the Flow's documents as ``ended_item_ids`` takes them, the ended ones included."""
    return get_store()._fetch_all(
        sa.select(_qi.id.label("item_id"), _q.doc_id, _d.group_id, _qi.asker_kind, _qi.asker_ai_run_id)
        .select_from(tables.documents).join(tables.questions, _q.doc_id == _d.doc_id)
        .join(tables.question_items, _qi.question_id == _q.id)
        .where(_d.group_id == group_id, _qi.answer_count == 0))


def documents_left_behind(group_id: str, doc_ids: Iterable[str]) -> dict[str, str]:
    """``{doc_id: node_key}`` of the documents a replaced attempt of the card ``node_key`` wrote last and that no card
    line shows any more."""
    doc_ids = set(doc_ids)
    replaced = _replaced_attempts({group_id}) if doc_ids else {}
    if not replaced:
        return {}
    left = _left_behind(_last_writers({group_id}, doc_ids), replaced, _card_lines({group_id}, doc_ids))
    return {doc_id: attempt["node_key"] for doc_id, attempt in left.items()}


def _asker_run(item: dict) -> Optional[str]:
    return (item.get("asker_ai_run_id") or None) if item.get("asker_kind") == "ai" else None


def _replaced_attempts(flows: set[str]) -> dict[str, dict]:
    """``{attempt_id: attempt}`` of the Flows' invalidated attempts whose card has a later attempt, whichever run of
    the Flow opened it: one that is open, one that ended, or one invalidated after it in its turn."""
    store = get_store()
    if not flows or not store.table_exists("graph_node_attempts") or not store.table_exists("graph_runs"):
        return {}
    cards: dict[tuple[str, str], list[dict]] = {}
    for row in store._fetch_all(
            sa.select(_a.attempt_id, _a.node_key, _a.status, _a.invalidated_reason, _a.created_at, _r.group_id)
            .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
            .where(_r.group_id.in_(sorted(flows)))):
        cards.setdefault((row["group_id"], row["node_key"]), []).append(row)
    replaced: dict[str, dict] = {}
    for attempts in cards.values():
        is_open = any(row["status"] == "active" for row in attempts)
        last_ended = max((row["created_at"] for row in attempts if row["status"] == "ended"), default="")
        last_invalidated = max((row["created_at"] for row in attempts if row["status"] == "invalidated"), default="")
        for row in attempts:
            opened = row["created_at"]
            if row["status"] == "invalidated" and (is_open or last_ended >= opened or last_invalidated > opened):
                replaced[row["attempt_id"]] = row
    return replaced


def _attempts_of_ai_runs(flows: set[str], ai_run_ids: set[str]) -> dict[str, set]:
    """``{ai_run_id: attempt ids}`` from the card tokens the AI runs carry and from the attempts' executions. None
    among the ids: a card token of a time before attempts were recorded."""
    if not ai_run_ids:
        return {}
    store = get_store()
    of_flows = sa.select(_r.run_id).where(_r.group_id.in_(sorted(flows)))
    rows = store._fetch_all(
        sa.select(_t.ai_run_id, _m.attempt_id).distinct().select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id.in_(of_flows), _t.ai_run_id.in_(sorted(ai_run_ids))))
    if store.table_exists("graph_attempt_runs"):
        rows = [*rows, *store._fetch_all(
            sa.select(_exec.ai_run_id, _exec.attempt_id).distinct()
            .where(_exec.run_id.in_(of_flows), _exec.ai_run_id.in_(sorted(ai_run_ids))))]
    found: dict[str, set] = {}
    for row in rows:
        found.setdefault(row["ai_run_id"], set()).add(row["attempt_id"])
    return found


def _event_data(row: dict) -> dict:
    try:
        data = json.loads(row.get("metadata") or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _last_writers(flows: set[str], doc_ids: set[str]) -> dict[str, dict]:
    """``{doc_id: {"attempt_id", "node_key"}}``: the attempt whose new/edit token registered the document last (the
    rule of ``run_store.registered_document_attempt``). A document no attempt registered is absent."""
    store = get_store()
    named = ([sa.or_(*[_w.metadata.like(f'%"{doc_id}"%') for doc_id in sorted(doc_ids)])]
             if len(doc_ids) <= _NAMED_DOCUMENTS else [])
    registered = [(data["token_id"], data["doc_id"]) for data in map(_event_data, store._fetch_all(
        sa.select(_w.metadata).where(_w.group_id.in_(sorted(flows)), _w.event_type == "token_consumed", *named)
        .order_by(_w.id.desc()))) if data.get("token_id") and data.get("doc_id") in doc_ids]
    if not registered:
        return {}
    mapped = {row["token_id"]: row for row in store._fetch_all(
        sa.select(_m.token_id, _m.attempt_id, _m.node_key, _t.action_scope)
        .select_from(tables.graph_run_token_map).outerjoin(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.token_id.in_(sorted({token_id for token_id, _doc in registered})), _m.attempt_id.is_not(None)))}
    if any(row["action_scope"] is None for row in mapped.values()):
        # A token deleted after it expired: its scope is still in the event of its issue.
        issued = {data.get("token_id"): data.get("action_scope") for data in map(_event_data, store._fetch_all(
            sa.select(_w.metadata).where(_w.group_id.in_(sorted(flows)), _w.event_type == "token_issued")))}
        for token_id, row in mapped.items():
            row["action_scope"] = row["action_scope"] or issued.get(token_id)
    writers: dict[str, dict] = {}
    for token_id, doc_id in registered:
        row = mapped.get(token_id)
        if row and row["action_scope"] in ("new", "edit"):
            writers.setdefault(doc_id, {"attempt_id": row["attempt_id"], "node_key": row["node_key"]})
    return writers


def _left_behind(writers: dict[str, dict], replaced: dict[str, dict],
                 listed: set[tuple[str, str, str]]) -> dict[str, dict]:
    """``{doc_id: attempt}`` of the documents whose last writer is a replaced attempt that did not hand them on and
    that are on none of the card lines ``listed``."""
    shown = {doc_id for _flow, _node_key, doc_id in listed}
    left = {}
    for doc_id, writer in writers.items():
        attempt = replaced.get(writer["attempt_id"])
        if attempt and doc_id not in shown and attempt["invalidated_reason"] not in KEPT_DOCUMENT_REASONS:
            left[doc_id] = attempt
    rejected = {doc_id for doc_id, attempt in left.items()
                if (attempt["invalidated_reason"] or "").startswith(_REJECTION_PREFIX)}
    for doc_id in _preserved(rejected):
        del left[doc_id]
    return left


def _preserved(doc_ids: set[str]) -> set[str]:
    """Those of ``doc_ids`` their latest document rejection preserved for the card."""
    store = get_store()
    if not doc_ids or not store.table_exists("graph_document_recovery_items"):
        return set()
    latest = {row["item_id"]: row["disposition"] for row in store._fetch_all(
        sa.select(_i.item_id, _i.disposition).where(_i.item_kind == "document", _i.item_id.in_(sorted(doc_ids)))
        .order_by(_i.generation))}
    return {doc_id for doc_id, disposition in latest.items() if disposition == "preserved"}


def _card_lines(flows: set[str], doc_ids: set[str]) -> set[tuple[str, str, str]]:
    """``(flow, node_key, doc_id)`` of the card lines that show one of ``doc_ids`` now. A line whose document was
    superseded shows the document that replaced it."""
    store = get_store()
    if not store.table_exists("graph_node_documents"):
        return set()
    return {(row["group_id"], row["node_key"], row["doc_id"]) for row in store._fetch_all(
        sa.select(_lines.group_id, _lines.node_key, _lines.doc_id).select_from(tables.graph_node_documents)
        .join(tables.documents, _d.doc_id == _lines.doc_id)
        .where(_lines.group_id.in_(sorted(flows)), _lines.doc_id.in_(sorted(doc_ids)),
               sa.func.coalesce(_d.superseded_by, "") == ""))}
