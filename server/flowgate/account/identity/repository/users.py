"""User CRUD."""
from __future__ import annotations
from typing import Optional, Any
from flowgate.infra.db.connection import get_store, now_iso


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
    return get_store()._fetch_one(
        "SELECT * FROM users WHERE user_id = ?", [user_id]
    )


def get_by_username(username: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM users WHERE username = ?", [username]
    )


def usernames_by_ids(user_ids: list[str]) -> dict[str, str]:
    """``{user_id: username}`` for the given ids in one query.

    Ids with no row (a removed user) are simply absent from the result.
    """
    ids = sorted({uid for uid in user_ids if uid})
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = get_store()._fetch_all(
        f"SELECT user_id, username FROM users WHERE user_id IN ({marks})", ids
    )
    return {row["user_id"]: row["username"] for row in rows if row.get("username")}


def get_by_email(email: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM users WHERE email = ?", [email]
    )


def list_users(is_active: int | None = None, limit: int = 100, offset: int = 0) -> list[dict]:
    store = get_store()
    if is_active is not None:
        return store._fetch_all(
            "SELECT * FROM users WHERE is_active = ? LIMIT ? OFFSET ?",
            [is_active, limit, offset],
        )
    return store._fetch_all(
        "SELECT * FROM users LIMIT ? OFFSET ?", [limit, offset]
    )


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
    store._execute(
        "INSERT INTO users (user_id, username, email, password, totp_secret, "
        "is_active, is_admin, first_login_required, created_at, updated_at, auth_source, display_name) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            row["user_id"], row["username"], row["email"], row["password"],
            row["totp_secret"], row["is_active"], row["is_admin"],
            row["first_login_required"], row["created_at"], row["updated_at"],
            row["auth_source"], row["display_name"],
        ],
    )
    _invalidate_auth_cache(row["user_id"])
    return get_by_id(row["user_id"])  # type: ignore[return-value]


def update(user_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("user_id", "created_at")}
    updates["updated_at"] = now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    # the administrator flag and the account state decide what the person may do: raise the
    # permission version in the same statement (design 0004-D §3.3).
    versioned = bool({"is_admin", "is_active"} & set(updates)) and _versions_enabled(store)
    if versioned:
        set_clause += ", authz_version = authz_version + 1"
    store._execute(
        f"UPDATE users SET {set_clause} WHERE user_id = ?",
        [*updates.values(), user_id],
    )
    if versioned:
        _drop_permission_cache(user_id)
    # the auth path caches this row for a few seconds; a change to
    # is_active / is_admin must not wait for the TTL.
    _invalidate_auth_cache(user_id)
    return get_by_id(user_id)


def delete(user_id: str) -> None:
    get_store()._execute("DELETE FROM users WHERE user_id = ?", [user_id])
    _invalidate_auth_cache(user_id)
