"""Each user's display order of AI (migration 185).

One list over the system AI and the user's own AI. It orders every AI selection list the user
sees; it is never a fallback order (that stays ai_providers.sort_order of the system rows).
An AI missing from the list (added later) is shown after the listed ones, in its own order.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_o = tables.user_ai_order.c
_p = tables.ai_providers.c


def list_ids(user_id: str) -> list[str]:
    """The saved order (live AI only), first to last. Empty = never saved."""
    rows = get_store()._fetch_all(
        sa.select(_o.provider_id)
        .select_from(tables.user_ai_order)
        .join(tables.ai_providers, _p.provider_id == _o.provider_id)
        .where(_o.user_id == user_id, _p.deleted_at.is_(None))
        .order_by(_o.sort_order, _o.provider_id)
    )
    return [r["provider_id"] for r in rows]


def replace(store, user_id: str, provider_ids: list[str]) -> None:
    """Replace the user's order inside the caller's transaction (``store`` = the transaction)."""
    now = now_iso()
    store._execute(sa.delete(tables.user_ai_order).where(_o.user_id == user_id))
    for index, provider_id in enumerate(provider_ids):
        store._execute(
            sa.insert(tables.user_ai_order).values(
                user_id=user_id, provider_id=provider_id, sort_order=index, updated_at=now)
        )
