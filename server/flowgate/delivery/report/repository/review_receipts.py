"""Durable, single-use preflight receipts for AI review submissions."""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.review_dry_run_receipts.c


def supersede_active(token_id: str, superseded_at: str) -> None:
    get_store()._execute(
        sa.update(tables.review_dry_run_receipts)
        .where(_r.token_id == token_id, _r.used_at.is_(None), _r.superseded_at.is_(None))
        .values(superseded_at=superseded_at, updated_at=superseded_at)
    )


def create(*, receipt_id: str, token_id: str, project_id: str, group_id: Optional[str],
           doc_id: str, revision_no: int, payload_identity: str, issued_at: str,
           expires_at: str, encoding_provenance: Optional[str]) -> dict:
    store = get_store()
    store._execute(sa.insert(tables.review_dry_run_receipts).values(
        receipt_id=receipt_id, token_id=token_id, project_id=project_id, group_id=group_id, doc_id=doc_id,
        revision_no=revision_no, action_scope='review', payload_identity=payload_identity, issued_at=issued_at,
        expires_at=expires_at, used_at=None, superseded_at=None, encoding_provenance=encoding_provenance,
        created_at=issued_at, updated_at=issued_at))
    # SQLite lets this key be NULL and ``== None`` would match it: no receipt id matches no row.
    named = sa.null() if receipt_id is None else _r.receipt_id == receipt_id
    row = store._fetch_one(sa.select(tables.review_dry_run_receipts).where(named))
    if row is None:
        raise RuntimeError("review receipt readback failed after insert")
    return row


def get(receipt_id: str) -> Optional[dict]:
    # Same as create: no receipt id matches no row.
    named = sa.null() if receipt_id is None else _r.receipt_id == receipt_id
    return get_store()._fetch_one(sa.select(tables.review_dry_run_receipts).where(named))


def claim(*, receipt_id: str, token_id: str, project_id: str, group_id: Optional[str],
          doc_id: str, revision_no: int, payload_identity: str, claimed_at: str) -> bool:
    """CAS claim the exact still-live receipt. Must run in the review transaction."""
    # Same as create: no receipt id matches no row.
    named = sa.null() if receipt_id is None else _r.receipt_id == receipt_id
    # A receipt without a group is claimed only by a review without a group.
    same_group = _r.group_id.is_(None) if group_id is None else _r.group_id == group_id
    # Without a time no receipt is known to be alive (``>= None`` is refused by SQLAlchemy).
    alive = sa.null() if claimed_at is None else _r.expires_at >= claimed_at
    affected = get_store()._execute_affected(
        sa.update(tables.review_dry_run_receipts)
        .where(named, _r.token_id == token_id, _r.project_id == project_id, same_group,
               _r.doc_id == doc_id, _r.revision_no == revision_no, _r.action_scope == 'review',
               _r.payload_identity == payload_identity, _r.used_at.is_(None), _r.superseded_at.is_(None),
               alive)
        .values(used_at=claimed_at, updated_at=claimed_at)
    )
    return affected == 1
