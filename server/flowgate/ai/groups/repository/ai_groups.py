"""AI Group persistence.

A group is a team: members (AI connections), user-defined roles and a many-to-many
member/role mapping, plus an optional Supervisor member. The concrete runtime slots
(work_executor / reviewer / reworker) live in a separate layer, ai_group_runtime_bindings.
Provider ids are logical ids without FKs so a removed connection stays visible as broken.
The legacy ai_groups.*_provider_id columns (migration 124) are kept but never written.
Migration 130 adds team ON/OFF (`enabled`), the default team (`default_key`, UNIQUE) and
per-role evaluation criteria (`criteria`, JSON). Migration 135
takes groups out of the project. Migration 218 gives a group an owner:
`owner_user_id` NULL = an administrator's group, a user id = that user's own group. `owner_key`
('system' / 'user:<id>', see owner_key()) carries the per-owner UNIQUE rules: one name, one role
group and one default team (`default_key` = DEFAULT_KEY) among the administrator's groups, and
the same again inside each user's own groups.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

RUNTIME_SLOTS = ("work_executor", "reviewer", "reworker")
# default_key of the default team; NULL on every other team, so the UNIQUE index keeps one.
DEFAULT_KEY = "default"
SYSTEM_OWNER_KEY = "system"

_g = tables.ai_groups.c
_m = tables.ai_group_members.c
_r = tables.ai_group_roles.c
_mr = tables.ai_group_member_roles.c
_b = tables.ai_group_runtime_bindings.c

_COLUMNS = (_g.ai_group_id, _g.name, _g.name_key, _g.name_key_hash, _g.description,
            _g.supervisor_member_id, _g.enabled, _g.default_key, _g.group_type, _g.role_group_key,
            _g.owner_user_id, _g.owner_key, _g.created_at, _g.updated_at)
_MEMBER_COLUMNS = (_m.member_id, _m.ai_group_id, _m.provider_id, _m.created_at)
_ROLE_COLUMNS = (_r.role_id, _r.ai_group_id, _r.name, _r.name_key, _r.name_key_hash, _r.description, _r.criteria,
                 _r.position, _r.created_at, _r.updated_at)


# ── Groups ───────────────────────────────────────────────────────────────────

def owner_key(owner_user_id: Optional[str]) -> str:
    """The per-owner UNIQUE key: 'system' for an administrator's group, 'user:<id>' for a user's own."""
    return f"user:{owner_user_id}" if owner_user_id else SYSTEM_OWNER_KEY


def list_all() -> list[dict]:
    return get_store()._fetch_all(
        sa.select(*_COLUMNS).order_by(_g.updated_at.desc(), _g.ai_group_id))


def list_visible(user_id: Optional[str]) -> list[dict]:
    """The administrator's groups and the given user's own groups (no user = administrator's only)."""
    return get_store()._fetch_all(
        sa.select(*_COLUMNS).where(_g.owner_key.in_([SYSTEM_OWNER_KEY, owner_key(user_id)]))
        .order_by(_g.updated_at.desc(), _g.ai_group_id))


def get(ai_group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(*_COLUMNS).where(_g.ai_group_id == ai_group_id))


def get_role_group(owner_user_id: Optional[str] = None) -> Optional[dict]:
    """The role group of one owner: the administrator's (no owner) or that user's own."""
    return get_store()._fetch_one(
        sa.select(*_COLUMNS).where(_g.owner_key == owner_key(owner_user_id), _g.role_group_key == 'role'))


def get_default(owner_user_id: Optional[str] = None) -> Optional[dict]:
    """The default team of one owner: the administrator's (no owner) or that user's own."""
    return get_store()._fetch_one(
        sa.select(*_COLUMNS).where(_g.owner_key == owner_key(owner_user_id), _g.default_key == DEFAULT_KEY))


def get_by_name_hash(name_key_hash: str, owner_user_id: Optional[str] = None) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(*_COLUMNS).where(_g.owner_key == owner_key(owner_user_id), _g.name_key_hash == name_key_hash))


def create(row: dict) -> None:
    now = now_iso()
    get_store()._execute(sa.insert(tables.ai_groups).values(
        ai_group_id=row['ai_group_id'], name=row['name'], name_key=row['name_key'],
        name_key_hash=row['name_key_hash'], description=row['description'], supervisor_member_id=None,
        group_type=row.get('group_type', 'general'),
        role_group_key='role' if row.get('group_type') == 'role' else None,
        owner_user_id=row.get('owner_user_id') or None, owner_key=owner_key(row.get('owner_user_id')),
        created_at=now, updated_at=now))


def update(ai_group_id: str, row: dict) -> None:
    get_store()._execute(
        sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
        .values(name=row['name'], name_key=row['name_key'], name_key_hash=row['name_key_hash'],
                description=row['description'], updated_at=now_iso()))


def set_supervisor(ai_group_id: str, member_id: Optional[str]) -> None:
    get_store()._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                         .values(supervisor_member_id=member_id, updated_at=now_iso()))


def set_state(ai_group_id: str, *, enabled: Optional[bool] = None,
              is_default: Optional[bool] = None, owner_user_id: Optional[str] = None) -> None:
    """Team ON/OFF and default-team flag. Turning a team OFF also drops its default flag;
    making a team the default moves the flag off the same owner's previous default in one
    transaction (`owner_user_id` = the group's owner, None for an administrator's group)."""
    store = get_store()
    now = now_iso()
    with store.transaction():
        if enabled is not None:
            store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                           .values(enabled=1 if enabled else 0, updated_at=now))
            if not enabled:
                is_default = False
        if is_default is True:
            store._execute(
                sa.update(tables.ai_groups)
                .where(_g.owner_key == owner_key(owner_user_id), _g.default_key == DEFAULT_KEY,
                       _g.ai_group_id != ai_group_id)
                .values(default_key=None, updated_at=now))
            store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                           .values(default_key=DEFAULT_KEY, updated_at=now))
        elif is_default is False:
            store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                           .values(default_key=None, updated_at=now))


def touch(ai_group_id: str) -> None:
    get_store()._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                         .values(updated_at=now_iso()))


def delete(ai_group_id: str) -> None:
    # Children are removed explicitly as well so a connection without FK enforcement
    # (SQLite with foreign_keys off) never leaves orphans behind.
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.ai_group_role_profiles)
                       .where(tables.ai_group_role_profiles.c.ai_group_id == ai_group_id))
        store._execute(sa.delete(tables.ai_group_member_roles).where(_mr.ai_group_id == ai_group_id))
        store._execute(sa.delete(tables.ai_group_runtime_bindings).where(_b.ai_group_id == ai_group_id))
        store._execute(sa.delete(tables.ai_group_roles).where(_r.ai_group_id == ai_group_id))
        store._execute(sa.delete(tables.ai_group_members).where(_m.ai_group_id == ai_group_id))
        store._execute(sa.delete(tables.ai_groups).where(_g.ai_group_id == ai_group_id))


# ── Members ──────────────────────────────────────────────────────────────────

def list_members(ai_group_ids: list[str]) -> list[dict]:
    if not ai_group_ids:
        return []
    return get_store()._fetch_all(
        sa.select(*_MEMBER_COLUMNS).where(_m.ai_group_id.in_(list(ai_group_ids)))
        .order_by(_m.created_at, _m.member_id))


def get_member(ai_group_id: str, member_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(*_MEMBER_COLUMNS).where(_m.ai_group_id == ai_group_id, _m.member_id == member_id))


def get_member_by_provider(ai_group_id: str, provider_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(*_MEMBER_COLUMNS).where(_m.ai_group_id == ai_group_id, _m.provider_id == provider_id))


def add_member(ai_group_id: str, member_id: str, provider_id: str) -> None:
    get_store()._execute(sa.insert(tables.ai_group_members).values(
        member_id=member_id, ai_group_id=ai_group_id, provider_id=provider_id, created_at=now_iso()))
    touch(ai_group_id)


def remove_member(ai_group_id: str, member_id: str, provider_id: str) -> None:
    """Drop the member, its role mappings, the runtime slots it held and, if it was the
    Supervisor, the Supervisor designation -- in one transaction."""
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.ai_group_member_roles).where(_mr.member_id == member_id))
        store._execute(sa.delete(tables.ai_group_runtime_bindings)
                       .where(_b.ai_group_id == ai_group_id, _b.provider_id == provider_id))
        store._execute(sa.update(tables.ai_groups)
                       .where(_g.ai_group_id == ai_group_id, _g.supervisor_member_id == member_id)
                       .values(supervisor_member_id=None))
        store._execute(sa.delete(tables.ai_group_members)
                       .where(_m.ai_group_id == ai_group_id, _m.member_id == member_id))
        store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                       .values(updated_at=now_iso()))


# ── Roles ────────────────────────────────────────────────────────────────────

def list_roles(ai_group_ids: list[str]) -> list[dict]:
    if not ai_group_ids:
        return []
    return get_store()._fetch_all(
        sa.select(*_ROLE_COLUMNS).where(_r.ai_group_id.in_(list(ai_group_ids)))
        .order_by(_r.position, _r.created_at, _r.role_id))


def get_role(ai_group_id: str, role_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(*_ROLE_COLUMNS).where(_r.ai_group_id == ai_group_id, _r.role_id == role_id))


def get_role_by_name_hash(ai_group_id: str, name_key_hash: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_r.role_id, _r.name_key)
        .where(_r.ai_group_id == ai_group_id, _r.name_key_hash == name_key_hash))


def next_role_position(ai_group_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.coalesce(sa.func.max(_r.position), 0).label("max_position"))
        .where(_r.ai_group_id == ai_group_id))
    return int(row["max_position"] if row else 0) + 1


def create_role(row: dict) -> None:
    now = now_iso()
    get_store()._execute(sa.insert(tables.ai_group_roles).values(
        role_id=row['role_id'], ai_group_id=row['ai_group_id'], name=row['name'], name_key=row['name_key'],
        name_key_hash=row['name_key_hash'], description=row['description'], criteria=row['criteria'],
        position=row['position'], created_at=now, updated_at=now))
    touch(row['ai_group_id'])


def update_role(ai_group_id: str, role_id: str, row: dict) -> None:
    get_store()._execute(
        sa.update(tables.ai_group_roles).where(_r.ai_group_id == ai_group_id, _r.role_id == role_id)
        .values(name=row['name'], name_key=row['name_key'], name_key_hash=row['name_key_hash'],
                description=row['description'], criteria=row['criteria'], updated_at=now_iso()))
    touch(ai_group_id)


def delete_role(ai_group_id: str, role_id: str) -> None:
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.ai_group_member_roles).where(_mr.role_id == role_id))
        store._execute(sa.delete(tables.ai_group_roles)
                       .where(_r.ai_group_id == ai_group_id, _r.role_id == role_id))
        store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id)
                       .values(updated_at=now_iso()))


# ── Member <-> role mapping (many-to-many) ─────────────────────────────────────

def list_mappings(ai_group_ids: list[str]) -> list[dict]:
    if not ai_group_ids:
        return []
    return get_store()._fetch_all(
        sa.select(_mr.member_id, _mr.role_id, _mr.ai_group_id).where(_mr.ai_group_id.in_(list(ai_group_ids)))
        .order_by(_mr.created_at, _mr.member_id, _mr.role_id))


def set_member_roles(ai_group_id: str, member_id: str, role_ids: list[str]) -> None:
    store = get_store()
    now = now_iso()
    with store.transaction():
        store._execute(sa.delete(tables.ai_group_member_roles).where(_mr.member_id == member_id))
        for role_id in role_ids:
            store._execute(sa.insert(tables.ai_group_member_roles).values(
                member_id=member_id, role_id=role_id, ai_group_id=ai_group_id, created_at=now))
        store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id).values(updated_at=now))


# ── Runtime slot binding (separate from team roles) ─────────────────────────────

def list_bindings(ai_group_ids: list[str]) -> list[dict]:
    if not ai_group_ids:
        return []
    return get_store()._fetch_all(
        sa.select(_b.ai_group_id, _b.slot, _b.provider_id, _b.updated_at)
        .where(_b.ai_group_id.in_(list(ai_group_ids))))


def replace_bindings(ai_group_id: str, bindings: dict[str, Optional[str]]) -> None:
    store = get_store()
    now = now_iso()
    with store.transaction():
        store._execute(sa.delete(tables.ai_group_runtime_bindings).where(_b.ai_group_id == ai_group_id))
        for slot in RUNTIME_SLOTS:
            provider_id = bindings.get(slot)
            if provider_id:
                store._execute(sa.insert(tables.ai_group_runtime_bindings).values(
                    ai_group_id=ai_group_id, slot=slot, provider_id=provider_id, updated_at=now))
        store._execute(sa.update(tables.ai_groups).where(_g.ai_group_id == ai_group_id).values(updated_at=now))
