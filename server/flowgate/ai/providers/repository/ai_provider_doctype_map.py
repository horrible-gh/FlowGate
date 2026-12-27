"""Per-document-type AI provider assignment CRUD (implementation).

Stores the project-scoped "document type -> provider" assignment rules the continuous chain's hop
provider decider reads at each step boundary. One row = one (project_id, doc_type)
assignment pointing at an ai_providers.provider_id.

The whole map for a project is replaced in ONE transaction (delete-all -> insert) so a
failed save never leaves a partial map, mirroring ai_providers.replace_scope. Reads return
rows in doc_type order for a stable UI; the resolver validates the provider against the
project's effective enabled chain, so this layer stays a plain store.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_m = tables.ai_provider_doctype_map.c
_COLUMNS = (_m.id, _m.project_id, _m.doc_type, _m.provider_id, _m.created_at, _m.updated_at)


def list_for_project(project_id: str) -> list[dict]:
    """Every assignment for one project in doc_type order."""
    return get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_m.project_id == project_id).order_by(_m.doc_type)
    )


def get_provider_for_type(project_id: str, doc_type: str) -> Optional[str]:
    """The assigned provider_id for one doc type, or None when unmapped.

    Pure lookup — callers (ai_settings_service.resolve_doctype_provider) still confirm the
    provider is in the project's effective enabled chain before pinning it."""
    row = get_store()._fetch_one(
        sa.select(_m.provider_id).where(_m.project_id == project_id, _m.doc_type == doc_type)
    )
    return row.get("provider_id") if row else None


def replace_for_project(project_id: str, assignments: list[dict]) -> None:
    """Replace one project's whole assignment map atomically (full-replace merge).

    `assignments` are dicts with {"doc_type", "provider_id"} — both already validated by the
    service. An empty list clears the project's map (back to default-provider behavior).
    """
    store = get_store()
    now = now_iso()
    with store.transaction() as s:
        s._execute(sa.delete(tables.ai_provider_doctype_map).where(_m.project_id == project_id))
        for a in assignments:
            s._execute(
                sa.insert(tables.ai_provider_doctype_map).values(
                    project_id=project_id, doc_type=a["doc_type"], provider_id=a["provider_id"],
                    created_at=now, updated_at=now,
                )
            )
