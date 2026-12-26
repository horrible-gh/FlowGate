"""Transactional access changes and rollback-only impact previews."""
from __future__ import annotations

from uuid import uuid4

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.rbac import permission as permissions
from flowgate.account.identity.workspaces.service import WorkspaceError

_u = tables.users.c
_rs = tables.rbac_state.c


class _Preview(Exception):
    def __init__(self, result):
        self.result = result


def audit(store, actor, operation, target):
    store._execute(sa.insert(tables.rbac_change_audit).values(
        change_id=uuid4().hex, actor_id=actor.get("user_id"), operation=operation, target_id=target,
        changed_at=now_iso()))


def _snapshot(store, projects):
    if not projects:
        return {}, {}
    result = {}
    admins = {project: set() for project in projects}
    for row in store._fetch_all(sa.select(_u.user_id).where(_u.is_active == 1)):
        uid = row["user_id"]
        grants = permissions.compute_grants(uid, store)
        for project in projects:
            role = permissions._best(grants.get(project))
            if role:
                result[(uid, project)] = role
            if role == "role_admin":
                admins[project].add(uid)
    return result, admins


def change(actor, operation, target, prepare, *, revision=None, preview=False):
    """Run authorization and writes under the same lock used by competing editors.

    prepare returns the affected project IDs and a callback applying the validated change.
    Preview uses the same callback and rolls the database transaction back.
    """
    store = get_store()
    try:
        with store.transaction():
            # The update serializes editors, including on SQLite where SELECT FOR UPDATE is absent.
            permissions.bump_global_version(store)
            current = store._fetch_one(
                sa.select(_rs.global_version).where(_rs.state_key == "global")
            )["global_version"] - 1
            # An actor without an id matches no row; comparing with None would look for a NULL id.
            state = store._fetch_one(
                sa.select(_u.is_active, _u.is_admin).where(_u.user_id == (actor.get("user_id") or "")))
            if not state or not state["is_active"] or bool(state["is_admin"]) != bool(actor.get("is_admin")):
                raise WorkspaceError(403, "actor_access_changed")
            projects, apply = prepare()
            if not preview and revision != current:
                raise WorkspaceError(409, "revision_conflict")
            before, old_admins = _snapshot(store, projects)
            result = apply()
            after, new_admins = _snapshot(store, projects)
            if any(old_admins[p] and not new_admins[p] for p in projects):
                raise WorkspaceError(409, "last_project_admin")
            if preview:
                impact = []
                for uid, project in sorted(before.keys() | after.keys()):
                    old, new = before.get((uid, project)), after.get((uid, project))
                    if old != new:
                        old_ids = permissions.role_permissions(old, store) if old else set()
                        new_ids = permissions.role_permissions(new, store) if new else set()
                        impact.append({"user_id": uid, "project_id": project, "before": old, "after": new,
                                       "gained": sorted(new_ids - old_ids), "lost": sorted(old_ids - new_ids)})
                raise _Preview({"revision": current, "impact": impact})
            audit(store, actor, operation, target)
            return {"revision": current + 1, "result": result}
    except _Preview as exc:
        return exc.result
