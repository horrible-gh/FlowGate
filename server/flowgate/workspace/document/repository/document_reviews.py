"""CRUD for AI review results in the document_reviews table.

A review is a child record attached to its target document, not a document itself (there is no V document).
Use the same get_store() plus inline SQL pattern as the closest sibling table, document_revisions.py.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.document_reviews.c


def insert_review(
    doc_id: str,
    revision_no: int,
    reviewer_id: str,
    verdict: str,
    findings_json: str,
    comment: Optional[str],
    reviewed_at: str,
    review_run_id: Optional[str] = None,
    requested_provider_id: Optional[str] = None,
    actual_provider_id: Optional[str] = None,
    actual_provider_name: Optional[str] = None,
    provider_source: Optional[str] = None,
    attempt_no: Optional[int] = None,
    fallback_used: Optional[bool] = None,
    review_intent: Optional[str] = None,
    superseded_review_id: Optional[int] = None,
) -> dict:
    """Insert one review result and return the inserted row.

    findings_json is a JSON array string such as [{"locus":..,"note":..}].
    The server derives the finding count with len(findings); the AI does not provide it.
    """
    store = get_store()
    now = now_iso()
    # the INSERT and the readback of the row it created are ONE
    # transaction. Split apart they were two autocommitted calls, so a readback (or
    # driver) failure after a successful INSERT left the review row behind while the
    # caller answered 500 -- a durable half-write no retry could clean up.
    with store.transaction() as s:
        s._execute(
            "INSERT INTO document_reviews "
            "(doc_id, revision_no, reviewer_id, verdict, findings, comment, reviewed_at, created_at, updated_at, "
            "review_run_id, requested_provider_id, actual_provider_id, actual_provider_name, "
            "provider_source, attempt_no, fallback_used, review_intent, superseded_review_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                doc_id, revision_no, reviewer_id, verdict, findings_json, comment, reviewed_at, now, now,
                review_run_id, requested_provider_id, actual_provider_id, actual_provider_name,
                provider_source, attempt_no,
                # fallback_used binds as a plain Optional[bool]: the old
                # 1/0-int coercion here was written for SQLite, but PostgreSQL's
                # fallback_used BOOLEAN column rejects an integer parameter outright
                # ("column ... is of type boolean but expression is of type integer").
                # sqlite3/psycopg2/pymysql each bind a native Python bool correctly for
                # their own column type (SQLite INTEGER CHECK(0,1), PostgreSQL/MySQL
                # BOOLEAN), so passing it straight through is the dialect-portable form.
                fallback_used, review_intent, superseded_review_id,
            ],
        )
        # Identify the row THIS statement inserted instead of re-reading "the newest
        # row in the table": ORDER BY id DESC LIMIT 1 hands back a concurrent writer's
        # review whenever two reviews land together. last_insert_rowid() is
        # connection-scoped and dialect.translate() rewrites it per backend
        # (PostgreSQL lastval(), MySQL LAST_INSERT_ID()), so reading it on the
        # transaction's own connection is exact on all three -- the same recipe
        # events.insert_event()/messages.create() already use.
        rid_row = s._fetch_one("SELECT last_insert_rowid() AS rid")
        new_id = rid_row.get("rid") if rid_row else None
        row = (
            s._fetch_one("SELECT * FROM document_reviews WHERE id = ?", [new_id])
            if new_id is not None else None
        )
        if row is None:
            # Fail closed inside the transaction: raising here rolls the INSERT back,
            # so "the caller saw an error" and "no review row exists" stay the same fact.
            raise RuntimeError(
                "document_reviews readback failed after insert "
                f"(doc_id={doc_id}, id={new_id!r})"
            )
        return row


def review_provider_payload(row: dict) -> dict:
    """The provider-provenance block every read surface exposes.

    Both surfaces (api/v1/document_routes._shape_review and
    documents/routers/documents._shape_review) build their review_provider block from
    here so the key set and the fallback_used semantic cannot drift apart.

    fallback_used is Optional[bool] end to end, and the raw value coming back out of a
    driver differs per dialect: SQLite's INTEGER CHECK(0,1) column reads as 0/1, MySQL's
    BOOLEAN/TINYINT as 0/1, PostgreSQL's BOOLEAN as a Python bool -- and NULL as None
    everywhere. The public JSON is true/false/null in all three cases, and null keeps
    meaning "there was no evidence to decide", never "no fallback happened".
    """
    raw = row.get("fallback_used")
    return {
        "run_id": row.get("review_run_id"),
        "requested_provider_id": row.get("requested_provider_id"),
        "actual_provider_id": row.get("actual_provider_id"),
        "actual_provider_name": row.get("actual_provider_name"),
        "provider_source": row.get("provider_source"),
        "attempt_no": row.get("attempt_no"),
        "fallback_used": None if raw is None else bool(raw),
    }


def list_by_doc(doc_id: str) -> list[dict]:
    """Return the document's full review history, newest first."""
    return get_store()._fetch_all(
        sa.select(tables.document_reviews).where(_r.doc_id == doc_id)
        .order_by(_r.created_at.desc(), _r.id.desc())
    )


def get_latest_for_revision(doc_id: str, revision_no: int) -> Optional[dict]:
    """Return the newest completed review for exactly one document revision.

    Review rows are immutable history.  Admission callers must use this revision-bound
    lookup instead of ``get_latest_by_doc`` so an older revision never blocks a new one.
    """
    return get_store()._fetch_one(
        sa.select(tables.document_reviews).where(_r.doc_id == doc_id, _r.revision_no == revision_no)
        .order_by(_r.created_at.desc(), _r.id.desc()).limit(1)
    )


def get_for_round(doc_id: str, revision_no: int, review_run_id: str) -> Optional[dict]:
    """The verdict one AI review round already registered, or None.

    The round key is the same triple ``document_review_rounds`` claims, so this answers
    "which row won this round" -- for the duplicate-submission response, and for the
    barrier itself, which reads this table as well as the claim table so that a verdict
    written before the claim table existed still closes its round.

    Oldest first: the FIRST durable verdict is the round's result, so on legacy
    history that predates the barrier this names the row that actually won rather than the
    duplicate that followed it.  From now on the barrier makes at most one row match.
    """
    # A missing run matches no row; ``== None`` would match the rows without a run.
    of_run = sa.null() if review_run_id is None else _r.review_run_id == review_run_id
    return get_store()._fetch_one(
        sa.select(tables.document_reviews)
        .where(_r.doc_id == doc_id, _r.revision_no == revision_no, of_run)
        .order_by(_r.created_at.asc(), _r.id.asc()).limit(1)
    )


def get_latest_by_doc(doc_id: str) -> Optional[dict]:
    """Return the document's latest review."""
    return get_store()._fetch_one(
        sa.select(tables.document_reviews).where(_r.doc_id == doc_id)
        .order_by(_r.created_at.desc(), _r.id.desc()).limit(1)
    )


def get_by_id(review_id: int) -> Optional[dict]:
    """Return one review row by its primary key.

    SS3: an automatic rejection stores only ``review_id`` (the review row it
    came from) in ``documents.rejection_history`` -- this is the join a read path uses to
    resolve that id back to the review's ``actual_provider_name`` without duplicating the
    provider snapshot into the rejection item itself.
    """
    return get_store()._fetch_one(sa.select(tables.document_reviews).where(_r.id == review_id))


# ── who acted, read from the row (existing rows are never rewritten) ──

def review_actor(row: dict) -> dict:
    """The actor of a review: the AI provider that ran it when the row carries provider evidence
    (``actual_provider_id``) -- an existing row whose ``reviewer_id`` holds the run's issuer reads as that AI too,
    the issuer then shown as ``requested_by`` only -- else the stored reviewer."""
    provider = row.get("actual_provider_id")
    reviewer = row.get("reviewer_id")
    if provider:
        return {"actor_kind": "ai", "actor_id": provider, "actor_name": row.get("actual_provider_name"),
                "requested_by": reviewer if reviewer and reviewer != provider else None}
    return {"actor_kind": "user" if reviewer else None, "actor_id": reviewer, "actor_name": None, "requested_by": None}


def _item_actor(provider: Optional[dict], stored: Optional[str], kind: Optional[str],
                requested_by: Optional[str]) -> dict:
    provider = provider or {}
    provider_id = provider.get("ai_provider_id")
    if kind == "ai" or provider_id:
        actor_id = provider_id or stored
        return {"actor_kind": "ai", "actor_id": actor_id, "actor_name": provider.get("ai_provider_name"),
                "requested_by": requested_by or (stored if stored and stored != actor_id else None)}
    return {"actor_kind": "user" if stored else None, "actor_id": stored, "actor_name": None,
            "requested_by": requested_by}


def rejection_actors(item: dict) -> dict:
    """``rejection_actor`` / ``response_actor`` of one rejection_history item already carrying its provider evidence
    (``rejection_provider`` / ``response_provider``, ``pipeline_service.rejection_provenance_view``): an automatic
    rejection's AI reviewer and the AI that wrote the response, the issuer as ``requested_by`` only -- for an existing
    item whose ``rejected_by`` / ``response_recorded_by`` holds the issuer as well. A person's rejection stays theirs."""
    out = dict(item)
    out["rejection_actor"] = _item_actor(item.get("rejection_provider"), item.get("rejected_by"),
                                         item.get("rejected_by_kind"), item.get("requested_by"))
    if item.get("ai_response") is not None or item.get("response_recorded_by"):
        out["response_actor"] = _item_actor(item.get("response_provider"), item.get("response_recorded_by"), None,
                                            item.get("response_requested_by"))
    else:
        out["response_actor"] = None
    return out
