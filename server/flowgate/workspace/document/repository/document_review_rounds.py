"""Semantic claims for one AI review round.

A review round is ``(review_run_id, doc_id, revision_no)``: the server-owned ai-invoke
run that is reviewing, the document, and the round revision it reviewed
(:func:`round_revision`: the document's ``revision_no`` plus the change number of the test
card scenario it anchors, 0 for any other document).  Two submissions that
share all three belong to the SAME round however they differ otherwise --
``attempt_no`` names a provider launch rather than a round, and a
requested/actual provider difference is a fallback inside one round, not a new one.  An
explicit rerun is a different run id, so it keeps its own claim and its own row.

The table's PRIMARY KEY *is* the barrier.  ``claim()`` runs inside the same transaction
as the ``document_reviews`` INSERT it protects, so "this round is claimed" and "this
round has a durable verdict" are one fact: a rolled-back registration leaves neither
behind, and two review tokens racing the same round cannot both commit.

Why a separate table instead of a UNIQUE index on ``document_reviews``: existing
deployments already carry duplicate review history written before this barrier, so an index added to that table could fail to build at boot.  Legacy / manual /
copy-mention rows -- the ones with ``review_run_id`` NULL -- stay outside it entirely.

That table being separate makes the deployment boundary its own problem, so the barrier
reads BOTH records of a round: the claim, and the ``document_reviews`` row that names the
same identity.  Migration 113 backfills every non-NULL ``(run, doc, revision)`` identity
that already exists, and :func:`existing_verdict` covers the rest of the boundary -- a row
an old process writes during a rolling deploy, after 113 already ran, carries no claim and
would otherwise let a second verdict through.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.verify.repository import scenario_store
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.document_reviews.c
_c = tables.document_review_round_claims.c


class RoundAlreadyClaimed(Exception):
    """This review round is already registered, so its verdict is already durable."""


def round_revision(doc: Optional[dict]) -> int:
    """The revision a review of ``doc`` is registered under: its ``revision_no`` plus the ``change_seq`` of the
    test card scenario it anchors (0 for any other document, so every other document keeps its plain revision).

    A scenario anchor is reworked through the scenario API and never gets a new revision, while each change of its
    scenario raises the change number. Both numbers only go up, so the sum moves exactly when either does: one
    review round per sum. The review registration records it as the review row's ``revision_no``, and every reader
    that matches review rows to the document (the round barrier, the loop's round view, the pass and the approval
    pin) compares it with this value of the document."""
    revision = int((doc or {}).get("revision_no") or 0)
    scenario = scenario_store.scenario_of_anchor(doc)
    return revision + int((scenario or {}).get("change_seq") or 0)


def decided_round(doc: Optional[dict], review_run_id: Optional[str]) -> Optional[int]:
    """The review round a review run's loop ended ``doc`` in, read from the verdict rows the run registered rather
    than from the document as it is now.

    A test card's scenario anchor: its loop stops on a verdict (a test card's spent count stops on the issues of its
    last review, never after an unreviewed rework), so the decided round is the one that verdict row was registered
    under -- the newest round (``revision_no``, :func:`round_revision`) the run registered for the anchor. A scenario
    change after that verdict is a later round no review answered, never the decided one. None when the run
    registered no verdict for the anchor: there is no reviewed round to pin, and the caller refuses.

    Every other document: its plain revision (:func:`round_revision`). A work card's loop may stop after the rework
    that spent its count without reviewing it, and that revision is the one the loop decided on."""
    if scenario_store.scenario_of_anchor(doc) is None:
        return int((doc or {}).get("revision_no") or 0)
    if not review_run_id:
        return None
    row = get_store()._fetch_one(
        sa.select(sa.func.max(_r.revision_no).label("round_no"))
        .where(_r.doc_id == doc["doc_id"], _r.review_run_id == review_run_id)
    )
    value = (row or {}).get("round_no")
    return None if value is None else int(value)


def get(review_run_id: str, doc_id: str, revision_no: int) -> Optional[dict]:
    """The claim row for one round, or None."""
    return get_store()._fetch_one(
        sa.select(tables.document_review_round_claims)
        .where(_c.review_run_id == review_run_id, _c.doc_id == doc_id, _c.revision_no == int(revision_no))
    )


def existing_verdict(
    review_run_id: str, doc_id: str, revision_no: int
) -> Optional[dict]:
    """The verdict row this round already registered in ``document_reviews``, or None.

    The second source of the barrier, and the one that closes the deployment boundary.
    The claim table is born empty: it cannot answer for a round whose verdict was written
    before the deployment that created it, nor for one an old process writes after
    migration 113 has already run.  A review token issued before the deploy and submitted
    after it addresses exactly such a round, and ``document_reviews`` is the durable
    record of the same ``(review_run_id, doc_id, revision_no)`` identity, so it is read
    alongside the claim rather than trusted to have a claim beside it.
    """
    from flowgate.workspace.document.repository import document_reviews

    return document_reviews.get_for_round(doc_id, revision_no, review_run_id)


def is_registered(review_run_id: str, doc_id: str, revision_no: int) -> bool:
    """True when this round already holds a durable verdict, by either record.

    Used at the pre-write check and again after a rollback to tell a concurrent (or
    already-committed) winner apart from a real DB fault.
    """
    if get(review_run_id, doc_id, revision_no) is not None:
        return True
    return existing_verdict(review_run_id, doc_id, revision_no) is not None


def claim(
    review_run_id: str,
    doc_id: str,
    revision_no: int,
    token_id: Optional[str] = None,
) -> None:
    """Reserve one review round, or raise :class:`RoundAlreadyClaimed`.

    Call this inside the registration transaction, immediately before the review INSERT.

    A plain INSERT against the composite PRIMARY KEY is the whole mechanism: it is
    atomic on all three backends with no dialect-specific upsert syntax, and it needs no
    "SELECT then INSERT" window for a second writer to slip through.  Every driver error
    is translated to ``RoundAlreadyClaimed`` because a PostgreSQL failure aborts the
    surrounding transaction and the statement that failed can no longer be interrogated
    from inside it; the caller re-reads with :func:`is_registered` AFTER the rollback and
    only then decides between "a winner already owns this round" and a real DB fault.
    That is the same rollback-then-classify shape the review receipt CAS already uses.
    """
    if existing_verdict(review_run_id, doc_id, revision_no) is not None:
        # Absorb a round whose verdict is durable but unclaimed (the deployment
        # boundary, see :func:`existing_verdict`). Read inside the caller's
        # transaction, so it sees the same committed state the INSERT below would
        # have to live with. It does not weaken the PRIMARY KEY: two racing
        # submissions both pass this read and the key still picks one winner -- this
        # only adds the rows the key cannot see because they predate it.
        raise RoundAlreadyClaimed(
            f"round {review_run_id}/{doc_id}/{revision_no} already holds a verdict"
        )
    now = now_iso()
    try:
        get_store()._execute(
            sa.insert(tables.document_review_round_claims).values(
                review_run_id=review_run_id, doc_id=doc_id, revision_no=int(revision_no), token_id=token_id,
                claimed_at=now, created_at=now)
        )
    except Exception as exc:  # noqa: BLE001 -- classified by the caller after rollback
        raise RoundAlreadyClaimed(str(exc)) from exc
