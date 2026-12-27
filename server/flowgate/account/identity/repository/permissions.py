"""Permission CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_p = tables.permissions.c
_rp = tables.role_permissions.c


def _invalidate_permission_cache() -> None:
    """Drop rbac.permission_service's cache after a role_permissions change.

    that cache holds resolved permission sets for 30 minutes and was
    only invalidated on role *assignment*. Editing a role's permissions changes
    what every holder of that role may do, so it has to clear too. Imported
    lazily — the db package must not import rbac at module load time.
    """
    try:
        from flowgate.account.identity.rbac import permission as permission_service
    except Exception:
        return
    permission_service.invalidate_all()


def get_by_id(permission_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.permissions).where(_p.permission_id == permission_id))


def list_permissions() -> list[dict]:
    return get_store()._fetch_all(sa.select(tables.permissions).order_by(_p.permission_id))


def list_by_role(role_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.permissions)
        .join(tables.role_permissions, _p.permission_id == _rp.permission_id)
        .where(_rp.role_id == role_id).order_by(_p.permission_id))


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.permissions).values(
        permission_id=data["permission_id"], permission_name=data["permission_name"],
        description=data.get("description"), created_at=data.get("created_at", now)))
    return get_by_id(data["permission_id"])  # type: ignore[return-value]


def delete(permission_id: str) -> None:
    get_store()._execute(sa.delete(tables.permissions).where(_p.permission_id == permission_id))
    _invalidate_permission_cache()


def assign_to_role(role_id: str, permission_id: str) -> None:
    get_store()._execute(
        "INSERT INTO role_permissions (role_id, permission_id) VALUES (?, ?)"
        " ON CONFLICT DO NOTHING",
        [role_id, permission_id],
    )
    _invalidate_permission_cache()


def revoke_from_role(role_id: str, permission_id: str) -> None:
    get_store()._execute(
        sa.delete(tables.role_permissions)
        .where(_rp.role_id == role_id, _rp.permission_id == permission_id))
    _invalidate_permission_cache()
