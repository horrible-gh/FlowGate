"""Merge-session claim rows (~, migration 181).

One ``git_merge_session_claim`` row per merge session, created empty on first use. Every
write follows the ``git_concurrency`` contract: the WHERE carries the previously observed
``claim_token`` and success is the affected-row count from ``_execute_affected`` — never a
re-read. Time columns hold ``now_iso()`` strings computed by the caller; no DB clock
function appears in a condition.

Note on MySQL/MariaDB (they report *changed*, not *matched*, rows): ``take`` and
``release`` always change ``claim_token``, so their count is exact on every dialect.
``renew`` can report 0 on MySQL when the new ``lease_until`` equals the stored one (a
same-second renewal); the service therefore never trusts ``renew`` alone and decides
with ``fence``, which reads the row (see ``services/git/session_claim.py``).
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import request_cache as _request_cache
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, is_unique_violation

_c = tables.git_merge_session_claim.c

TABLE = "git_merge_session_claim"
COLUMNS = (
    "merge_id", "claim_token", "owner_instance_id", "purpose", "claimed_at", "lease_until",
    "last_owner_instance_id", "last_purpose", "last_outcome", "last_released_at",
)


def get(merge_id: int) -> Optional[dict]:
    """The current row (never a request-cached copy: another instance may have written)."""
    _request_cache.invalidate()
    return get_store()._fetch_one(
        sa.select(tables.git_merge_session_claim).where(_c.merge_id == int(merge_id))
    )


def ensure_row(merge_id: int) -> None:
    """Insert the empty row once; a concurrent insert of the same row is ignored."""
    if get(merge_id) is not None:
        return
    try:
        get_store()._execute(
            sa.insert(tables.git_merge_session_claim).values(merge_id=int(merge_id))
        )
    except Exception as exc:
        if not is_unique_violation(exc):
            raise


def take(merge_id: int, observed_token: Optional[str], *, token: str, owner: str,
         purpose: str, claimed_at: str, lease_until: str,
         reclaimed: Optional[dict] = None) -> int:
    """CAS acquisition. 1 = this caller holds the claim, 0 = it lost the race.

    ``observed_token`` None means "the row was free" (``claim_token IS NULL``). A stale
    reclaim passes ``reclaimed`` = {owner, purpose, outcome, at}: the forced end of the
    previous holder is written to ``last_*`` in the same statement."""
    values = {"claim_token": token, "owner_instance_id": owner, "purpose": purpose,
              "claimed_at": claimed_at, "lease_until": lease_until}
    if reclaimed is not None:
        values.update(last_owner_instance_id=reclaimed.get("owner"), last_purpose=reclaimed.get("purpose"),
                      last_outcome=reclaimed.get("outcome"), last_released_at=reclaimed.get("at"))
    held = _c.claim_token.is_(None) if observed_token is None else _c.claim_token == observed_token
    return get_store()._execute_affected(
        sa.update(tables.git_merge_session_claim).where(_c.merge_id == int(merge_id), held).values(values)
    )


def renew(merge_id: int, token: str, lease_until: str) -> int:
    """Token CAS lease extension (see the module note on MySQL same-second renewals)."""
    # A missing token matches no row; ``== None`` would match a free claim.
    held = sa.null() if token is None else _c.claim_token == token
    return get_store()._execute_affected(
        sa.update(tables.git_merge_session_claim).where(_c.merge_id == int(merge_id), held)
        .values(lease_until=lease_until)
    )


def release(merge_id: int, token: str, *, owner: Optional[str], purpose: Optional[str],
            outcome: Optional[str], released_at: str) -> int:
    """Token CAS release: the claim columns go NULL and ``last_*`` record this holder."""
    # Same as renew: a missing token matches no row.
    held = sa.null() if token is None else _c.claim_token == token
    return get_store()._execute_affected(
        sa.update(tables.git_merge_session_claim).where(_c.merge_id == int(merge_id), held)
        .values(claim_token=None, owner_instance_id=None, purpose=None, claimed_at=None, lease_until=None,
                last_owner_instance_id=owner, last_purpose=purpose,
                last_outcome=(outcome or "")[:128] or None, last_released_at=released_at)
    )
