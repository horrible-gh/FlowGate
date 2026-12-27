"""Document type label lookup with locale support and in-memory caching.

Replaces hardcoded type-label dicts in service layer.
Fallback order: requested locale → 'en' → type_code itself.
"""
from __future__ import annotations

import threading
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_t = tables.document_types.c
_n = tables.document_type_names.c

_cache: dict[tuple, dict[str, str]] = {}
_lock = threading.Lock()


def get_type_name(type_code: str, locale: str = "en") -> str:
    """Return the localized display name for *type_code*.

    Fallback order:
      1. ``locale`` row in document_type_names
      2. ``'en'`` row (if locale != 'en')
      3. ``type_code`` itself
    """
    m = get_type_names_map(locale)
    if type_code in m:
        return m[type_code]
    return type_code


def get_type_names_map(locale: str = "en") -> dict[str, str]:
    """{type_code: type_name} map for all global system types at *locale*.

    Results are cached per locale. Call ``invalidate_type_label_cache()``
    after any document_types / document_type_names write.
    """
    key = (locale,)
    if key not in _cache:
        with _lock:
            if key not in _cache:
                # an empty result is deliberately NOT cached.
                # ``_load_type_names_map`` returns {} both for "no rows" and for "the
                # query raised", and this line previously stored that {} under the key
                # unconditionally — after which ``key not in _cache`` was false forever,
                # so a single transient DB error pinned every document type to its bare
                # type_code ("R" instead of "Request") for the entire life of the
                # process, with no recovery short of a write path happening to call
                # invalidate_type_label_cache(). Skipping the cache write costs one
                # retry per lookup while the table is genuinely empty (a fresh install
                # before seeding) and self-heals the moment rows appear.
                #
                # The double-checked lock around the load is intentional and stays: it
                # is what keeps a cold cache from stampeding the DB with one identical
                # query per concurrent request. Measured on the 0279 fix bench, 8
                # concurrent cold lookups against a 0.3s query complete in 0.30s total
                # under this pattern — the waiters block on the lock, then find the
                # cache warm and never query at all. Moving the load outside the lock
                # to "avoid the convoy" was tried and rejected: it produced 8 duplicate
                # queries for exactly the same 0.30s wall time.
                loaded = _load_type_names_map(locale)
                if not loaded:
                    return loaded
                _cache[key] = loaded
    return _cache[key]


def _load_type_names_map(locale: str) -> dict[str, str]:
    try:
        store = get_store()
        names = sa.select(_n.type_name).where(_n.document_type_id == _t.id)
        rows = store._fetch_all(
            sa.select(
                _t.type_code,
                sa.func.coalesce(
                    names.where(_n.locale == locale).scalar_subquery(),
                    names.where(_n.locale == "en").scalar_subquery(),
                    _t.type_code,
                ).label("type_name"),
            )
            .where(_t.project_id.is_(None)).order_by(_t.sort_order)
        )
    except Exception:
        return {}
    return {r["type_code"]: r["type_name"] for r in rows}


def invalidate_type_label_cache() -> None:
    """Clear the in-memory type label cache.

    Call this after any document_type or document_type_names update so the
    next request fetches fresh labels from the database.
    """
    with _lock:
        _cache.clear()
