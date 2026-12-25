"""User CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import dialect, tables
from flowgate.infra.db.connection import get_store, is_unique_violation, isolated_read, now_iso

_u = tables.users.c
_rt = tables.refresh_tokens.c

# The reserved account every installation has (login disabled). It stands for "nobody known" where a column must name
# a user, as ``workflow_events.actor_user_id`` does (NOT NULL and a foreign key to ``users``).
SYSTEM_USER_ID = "u-system"


class UsernameAlreadyExists(Exception):
    """The requested username is already reserved by another user."""


class EmailAlreadyExists(Exception):
    """The requested email address already belongs to another user."""


def public_email(value):
    """Hide the internal no-email marker at every public response boundary."""
    return None if str(value).startswith("os-no-email:") else value


def _invalidate_auth_cache(user_id: str) -> None:
    """Drop the auth middleware's cached copy of this user row.

    is_active / is_admin gate access, so a change must apply immediately rather
    than at TTL expiry. Imported lazily: `flowgate.account.identity.auth.__init__` pulls
    in middleware and auth_api, which import this module back.
    """
    try:
        from flowgate.account.identity.auth import cache as auth_cache
    except Exception:
        return
    auth_cache.invalidate_user(user_id)



def _versions_enabled(store) -> bool:
    """True once deploy SQL 214 (users.authz_version) is in place."""
    try:
        from flowgate.account.identity.rbac import permission as permission_service

        return bool(permission_service._caps(store)["versions"])
    except Exception:  # noqa: BLE001 -- a store without the schema helpers (test double) has no versions
        return False


def _drop_permission_cache(user_id: str) -> None:
    try:
        from flowgate.account.identity.rbac import permission as permission_service
    except Exception:
        return
    permission_service.invalidate_cache(user_id)


def get_by_id(user_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.users).where(_u.user_id == user_id))


def known_user_id(*candidates: Optional[str]) -> str:
    """The first of ``candidates`` that is a stored account other than the reserved one, else ``SYSTEM_USER_ID``.

    For a write that must name a user while the value at hand may be none: a test run keeps who started it in a
    column without a foreign key, and older rows hold the word ``system`` there.
    """
    for user_id in candidates:
        if user_id and user_id != SYSTEM_USER_ID and get_by_id(user_id) is not None:
            return user_id
    return SYSTEM_USER_ID


def get_by_username(username: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.users).where(_u.username == username))


def usernames_by_ids(user_ids: list[str]) -> dict[str, str]:
    """``{user_id: username}`` for the given ids in one query.

    Ids with no row (a removed user) are simply absent from the result.
    """
    ids = sorted({uid for uid in user_ids if uid})
    if not ids:
        return {}
    rows = get_store()._fetch_all(sa.select(_u.user_id, _u.username).where(_u.user_id.in_(ids)))
    return {row["user_id"]: row["username"] for row in rows if row.get("username")}


def get_by_email(email: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.users).where(_u.email == email))


def list_users(is_active: int | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
    store = get_store()
    if is_active is not None:
        return store._fetch_all(
            sa.select(tables.users).where(_u.is_active == is_active).limit(limit).offset(offset))
    return store._fetch_all(sa.select(tables.users).limit(limit).offset(offset))


def _write_identity(store, statement, user_id: str, *, username: Optional[str] = None,
                    email: Optional[str] = None) -> None:
    """Run the INSERT or UPDATE that gives ``user_id`` the name ``username`` and / or the address ``email``.

    The statement runs under a savepoint: when a unique key refuses it, the caller's transaction can still be read
    (PostgreSQL otherwise refuses every statement after a failed one). ``UsernameAlreadyExists`` when another user holds
    the name, else ``EmailAlreadyExists`` when another user holds the address; any other refusal is raised as it came.
    """
    with store.transaction():
        try:
            isolated_read(lambda: store._execute(statement), "fg_user_identity_write")
        except Exception as exc:
            if not is_unique_violation(exc):
                raise
            for value, holder_of, refusal in ((username, get_by_username, UsernameAlreadyExists),
                                              (email, get_by_email, EmailAlreadyExists)):
                holder = holder_of(value) if value is not None else None
                if holder and holder["user_id"] != user_id:
                    raise refusal() from None
            raise


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    row = {
        "user_id": data["user_id"],
        "username": data["username"],
        "email": data["email"],
        "password": data["password"],
        "totp_secret": data.get("totp_secret"),
        "is_active": data.get("is_active", 1),
        "is_admin": data.get("is_admin", 0),
        "first_login_required": data.get("first_login_required", 0),
        "created_at": data.get("created_at", now),
        "updated_at": data.get("updated_at", now),
        "auth_source": data.get("auth_source", "local"),
        "display_name": data.get("display_name"),
    }
    _write_identity(store, sa.insert(tables.users).values(row), row["user_id"],
                    username=row["username"], email=row["email"])
    _invalidate_auth_cache(row["user_id"])
    return get_by_id(row["user_id"])  # type: ignore[return-value]


def update(user_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("user_id", "created_at")}
    updates["updated_at"] = now_iso()
    # the administrator flag and the account state decide what the person may do: raise the
    # permission version in the same statement.
    versioned = bool({"is_admin", "is_active"} & set(updates)) and _versions_enabled(store)
    if versioned:
        updates["authz_version"] = _u.authz_version + 1
    statement = sa.update(tables.users).where(_u.user_id == user_id).values(updates)
    if "username" in updates or "email" in updates:
        _write_identity(store, statement, user_id, username=updates.get("username"), email=updates.get("email"))
    else:
        store._execute(statement)
    if versioned:
        _drop_permission_cache(user_id)
    # the auth path caches this row for a few seconds; a change to
    # is_active / is_admin must not wait for the TTL.
    _invalidate_auth_cache(user_id)
    return get_by_id(user_id)


def delete(user_id: str) -> None:
    store = get_store()
    remove = sa.delete(tables.users).where(_u.user_id == user_id)
    if store.dialect == dialect.MYSQL:
        # A refreshed token points at the one that replaced it. The user's tokens go with the user, and
        # MariaDB refuses to delete a token another one still points at, even one deleted by the same statement.
        with store.transaction():
            store._execute(
                sa.update(tables.refresh_tokens)
                .where(_rt.user_id == user_id, _rt.replaced_by.is_not(None)).values(replaced_by=None))
            store._execute(remove)
    else:
        store._execute(remove)
    _invalidate_auth_cache(user_id)
