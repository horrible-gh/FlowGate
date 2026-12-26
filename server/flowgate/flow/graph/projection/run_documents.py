"""v0.1 records a run reads back (reconciliation). Never writes v0.1 tables.

- the documents registered with a node's work tokens: the inbox consumes the token after the
  document is stored and records ``workflow_events.token_consumed`` with ``{token_id, doc_id}``
  (``token_service.consume``) — the only place a document and its token meet in v0.1 data.
- the Flow's documents keyed by id, for supersede chains and review states.
"""
from __future__ import annotations

import json
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store


def registered_documents(flow_id: str, token_ids: Iterable[str], upto_event_id: Optional[int] = None) -> list[dict]:
    """Documents registered with any of ``token_ids``, in registration order (event id, doc_id) — only those
    registered by an event at or before ``upto_event_id`` when it is given (a node run's
    registration boundary)."""
    found = _registrations(flow_id, token_ids, upto_event_id)
    out: list[dict] = []
    for _id, doc_id in sorted(found):
        doc = db_documents.get_by_id(doc_id)
        if doc is not None and all(d["doc_id"] != doc_id for d in out):
            out.append(doc)
    return out


def _registrations(flow_id: str, token_ids: Iterable[str], upto_event_id: Optional[int] = None) -> list[tuple[int, str]]:
    """``(event id, doc_id)`` of every registration made with any of ``token_ids`` (unordered)."""
    found: list[tuple[int, str]] = []
    events = tables.workflow_events.c
    in_flow = sa.null() if flow_id is None else events.group_id == flow_id    # ``== None`` would be IS NULL
    for token_id in dict.fromkeys(t for t in token_ids if t):
        rows = get_store()._fetch_all(
            sa.select(events.id, events.metadata)
            .where(in_flow, events.event_type == "token_consumed",
                   events.metadata.like(f'%"token_id":"{token_id}"%'))
        )
        for row in rows or []:
            try:
                meta = json.loads(row.get("metadata") or "{}")
            except (TypeError, ValueError):
                continue
            event_id = int(row.get("id") or 0)
            if upto_event_id is not None and event_id > upto_event_id:
                continue
            if meta.get("token_id") == token_id and meta.get("doc_id"):
                found.append((event_id, str(meta["doc_id"])))
    return found


def taken_over_documents(flow_id: str, ended_token_ids: Iterable[str], kept_token_ids: Iterable[str]) -> set[str]:
    """The documents an ended attempt registered (``ended_token_ids``) that a later attempt whose documents stay
    the card's (``kept_token_ids``: ``run_store.kept_token_ids``) registered again afterwards — the latest registration
    wins. An ended attempt's scenario that a later attempt rewrote and had approved is that later attempt's document,
    however many attempts were opened before or after it; one the ended attempt wrote last stays its leftover."""
    last_kept: dict[str, int] = {}
    for event_id, doc_id in _registrations(flow_id, kept_token_ids):
        last_kept[doc_id] = max(event_id, last_kept.get(doc_id, 0))
    if not last_kept:
        return set()
    last_ended: dict[str, int] = {}
    for event_id, doc_id in _registrations(flow_id, ended_token_ids):
        last_ended[doc_id] = max(event_id, last_ended.get(doc_id, 0))
    return {doc_id for doc_id, event_id in last_kept.items() if event_id > last_ended.get(doc_id, -1)}


def without_taken_over(flow_id: str, run_id: str, node_key: str, ended_token_ids: Iterable[str],
                       stale: set[str]) -> set[str]:
    """``stale`` (the documents the node's ended attempts left behind) without those a later kept attempt took
    over (``taken_over_documents``) — the one rule both readers of a node's stale documents ask
    (``run_reads.invalidated_documents``, ``run_records.stale_documents``)."""
    if not stale:
        return stale
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415 — the store on use

    kept = run_store.kept_token_ids(run_id, node_key)
    return stale - taken_over_documents(flow_id, ended_token_ids, kept) if kept else stale


def flow_documents(flow_id: str) -> dict[str, dict]:
    """Every document of the Flow, any status, by doc_id."""
    return {d["doc_id"]: d for d in db_documents.get_documents_by_group_id(flow_id) or [] if d.get("doc_id")}


def document(doc_id: Optional[str]) -> Optional[dict]:
    return db_documents.get_by_id(doc_id) if doc_id else None
