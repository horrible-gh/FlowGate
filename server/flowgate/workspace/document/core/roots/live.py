"""Live workflow roots and the succession marks.

A Flow's live root is a document of type R/B that is not cancelled and has no ``superseded_by``. A root
succeeded by an R↔B succession conversion keeps its row (history, readable) but is never a live root
again; its successor carries ``meta.converted_from`` and the original ``meta.converted_to``, each
``{doc_id, mode: "succession", at, by}``.

The marks live inside the ``documents.meta`` TEXT JSON. They are always parsed here, in the application:
a missing key, another ``mode`` or a broken JSON is "no mark" (never an error), and no dialect JSON SQL is
used. ``superseded_by`` alone is not a succession: a card line replacement fills it too, so a write or an AI
start is refused by ``converted_root_refusal`` (both marks), never by ``superseded_by`` alone.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables

ROOT_TYPES = frozenset({"R", "B"})
SUCCESSION = "succession"
CANCELLED = "cancelled"
ROOT_SUPERSEDED = "root_superseded"
ROOT_SUPERSEDED_DETAIL = "This root was already succeeded by a later document; use the live root instead."


def meta_dict(meta: Any) -> dict:
    """``documents.meta`` as a dict; anything that is not a JSON object is ``{}``."""
    if isinstance(meta, dict):
        return meta
    if not isinstance(meta, str) or not meta.strip():
        return {}
    try:
        value = json.loads(meta)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def conversion_mark(doc: Optional[dict], key: str) -> Optional[dict]:
    """``meta.converted_from`` / ``meta.converted_to`` of a succession, or None (no mark, another mode)."""
    mark = meta_dict((doc or {}).get("meta")).get(key)
    if isinstance(mark, dict) and mark.get("mode") == SUCCESSION:
        return dict(mark)
    return None


def is_root_type(doc: Optional[dict]) -> bool:
    return str((doc or {}).get("type_code") or "").upper() in ROOT_TYPES


def is_live_root(doc: Optional[dict]) -> bool:
    """R/B, not cancelled, not superseded."""
    return (is_root_type(doc) and (doc or {}).get("status") != CANCELLED
            and not str((doc or {}).get("superseded_by") or "").strip())


def live_roots(docs: Iterable[dict]) -> list[dict]:
    return [d for d in docs or () if is_live_root(d)]


def is_succeeded_root(doc: Optional[dict]) -> bool:
    """A root whose live successor is another document (it has ``superseded_by``)."""
    return is_root_type(doc) and bool(str((doc or {}).get("superseded_by") or "").strip())


def is_converted_root(doc: Optional[dict]) -> bool:
    """A root an R↔B succession handed over: ``superseded_by`` and the ``meta.converted_to`` mark. Read-only history."""
    return is_succeeded_root(doc) and conversion_mark(doc, "converted_to") is not None


def _superseded_body(doc_id: Optional[str], live_doc_id: Optional[str]) -> dict:
    return {"error": ROOT_SUPERSEDED, "detail": ROOT_SUPERSEDED_DETAIL, "doc_id": doc_id,
            "live_root_doc_id": live_doc_id}


def converted_root_refusal(doc: Optional[dict]) -> Optional[dict]:
    """The flat 409 ``root_superseded`` body of a converted root, naming its live root; None for any other document."""
    if not is_converted_root(doc):
        return None
    return _superseded_body(doc.get("doc_id"), live_end_doc_id(doc))


def gone_document_refusal(doc_id: str, flow_id: Optional[str]) -> dict:
    """The same body for a document whose row is gone (a conversion that swaps the number deletes the old row).
    Nothing names its successor any more, so the live root is the Flow's one live root, else None."""
    from flowgate.workspace.document.repository import documents as db_docs

    roots = live_roots(db_docs.get_documents_by_group_id(flow_id) or []) if flow_id else []
    return _superseded_body(doc_id, roots[0]["doc_id"] if len(roots) == 1 else None)


def live_end_doc_id(doc: Optional[dict], docs_by_id: Optional[dict] = None) -> Optional[str]:
    """The live document at the end of ``doc``'s ``superseded_by`` chain (itself when it is live).

    ``docs_by_id``: the Flow's documents by doc_id; read from the DB when omitted. A cycle, a cancelled
    link, another Flow or a missing link ends with None (``supersede.live_end``)."""
    from flowgate.flow.graph.model.supersede import live_end

    if not doc:
        return None
    flow_id = doc.get("group_id")
    if not flow_id:
        return doc.get("doc_id") if is_live_root(doc) else None
    if docs_by_id is None:
        from flowgate.workspace.document.repository import documents as db_docs

        docs_by_id = {d["doc_id"]: d for d in db_docs.get_documents_by_group_id(flow_id) or [] if d.get("doc_id")}
    end, _hops = live_end(flow_id, doc, docs_by_id)
    return (end or {}).get("doc_id")


def in_succession_chain(doc: Optional[dict]) -> bool:
    """The document was made by a succession, or a predecessor handed over to it by one.

    ① its own ``meta.converted_from.mode == "succession"`` (no query), ② else every predecessor candidate
    ``SELECT doc_id, meta FROM documents WHERE superseded_by = ?`` whose ``meta.converted_to`` names it with
    ``mode == "succession"``."""
    if not doc or not doc.get("doc_id"):
        return False
    if conversion_mark(doc, "converted_from") is not None:
        return True
    return bool(_handed_over_to(doc["doc_id"]))


def _handed_over_to(doc_id: str) -> list[str]:
    """The documents a succession handed over to ``doc_id`` directly."""
    from flowgate.infra.db.connection import get_store

    _d = tables.documents.c
    rows = get_store()._fetch_all(
        sa.select(_d.doc_id, _d.meta).where(_d.superseded_by == doc_id).order_by(_d.doc_id))
    return [row["doc_id"] for row in rows or [] if conversion_mark(row, "converted_to") is not None]


def succession_predecessors(doc: Optional[dict]) -> list[str]:
    """Every earlier document of a root's succession chain, the nearest first; ``[]`` for any other document.

    A document replaced without a succession mark is no predecessor, and a cycle ends the walk."""
    if not is_root_type(doc) or not doc.get("doc_id"):
        return []
    found: list[str] = []
    pending = [doc["doc_id"]]
    while pending:
        for doc_id in _handed_over_to(pending.pop(0)):
            if doc_id != doc["doc_id"] and doc_id not in found:
                found.append(doc_id)
                pending.append(doc_id)
    return found
