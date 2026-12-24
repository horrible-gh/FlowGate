"""Authentication session persistence and display metadata."""
from __future__ import annotations
import uuid

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.auth import cache as _auth_cache

_s = tables.auth_sessions.c
_rt = tables.refresh_tokens.c

REVOKE_REASONS = {"logout", "remote", "revoke_others", "password_change", "reuse_detected", "admin"}

def parse_device_label(user_agent: str | None) -> str | None:
    if not user_agent:
        return None
    browser = next((label for needle, label in (
        ("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser/", "Samsung Internet"),
        ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
    ) if needle in user_agent), None)
    operating_system = next((label for needle, label in (
        ("Windows NT", "Windows"), ("iPhone", "iPhone"), ("iPad", "iPad"),
        ("Android", "Android"), ("Mac OS X", "macOS"), ("Linux", "Linux"),
    ) if needle in user_agent), None)
    if browser and operating_system:
        return f"{browser} · {operating_system}"[:64]
    return (browser or operating_system)

def resolve_ip_display(request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        leftmost = forwarded.split(",", 1)[0].strip()
        if leftmost:
            return leftmost
    client = request.client
    return client.host if client else None

def create_session(user_id: str, device_label: str | None = None, ip_display: str | None = None) -> str:
    sid, now = str(uuid.uuid4()), now_iso()
    get_store()._execute(sa.insert(tables.auth_sessions).values(
        session_id=sid, user_id=user_id, created_at=now, last_used_at=now,
        device_label=device_label[:64] if device_label else None, ip_display=ip_display))
    return sid

def create_request_session(user_id: str, request) -> str:
    return create_session(user_id, parse_device_label(request.headers.get("User-Agent")), resolve_ip_display(request))

def get_session(session_id: str) -> dict | None:
    return get_store()._fetch_one(sa.select(tables.auth_sessions).where(_s.session_id == session_id))

def is_session_active(session_id: str) -> bool:
    # one of the five fixed per-request auth queries. Every
    # revoke path below invalidates this entry, so a revocation is visible
    # immediately in-process rather than after the TTL.
    def _load() -> bool:
        row = get_session(session_id)
        return bool(row and row.get("revoked_at") is None)

    return _auth_cache.session_cache().get_or_load(session_id, _load)

def list_active_sessions(user_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(_s.session_id, _s.device_label, _s.ip_display, _s.created_at, _s.last_used_at)
        .where(_s.user_id == user_id, _s.revoked_at.is_(None)).order_by(_s.last_used_at.desc()))

def touch_session(session_id: str) -> None:
    get_store()._execute(
        sa.update(tables.auth_sessions).where(_s.session_id == session_id, _s.revoked_at.is_(None))
        .values(last_used_at=now_iso()))

def revoke_session(session_id: str, user_id: str, reason: str) -> bool:
    if reason not in REVOKE_REASONS:
        raise ValueError("invalid revoke reason")
    store, now = get_store(), now_iso()
    with store.transaction():
        row = store._fetch_one(
            sa.select(_s.session_id)
            .where(_s.session_id == session_id, _s.user_id == user_id, _s.revoked_at.is_(None)))
        if not row:
            return False
        store._execute(
            sa.update(tables.auth_sessions)
            .where(_s.session_id == session_id, _s.user_id == user_id, _s.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason))
        store._execute(
            sa.update(tables.refresh_tokens).where(_rt.session_id == session_id, _rt.revoked_at.is_(None))
            .values(revoked_at=now))
    _auth_cache.invalidate_session(session_id)
    return True

def revoke_other_sessions(user_id: str, current_sid: str, reason: str) -> int:
    if reason not in REVOKE_REASONS:
        raise ValueError("invalid revoke reason")
    store, now = get_store(), now_iso()
    # An unknown current session is not "every session": ``!= None`` would be IS NOT NULL and match them all.
    other = sa.null() if current_sid is None else _s.session_id != current_sid
    of_other = sa.null() if current_sid is None else _rt.session_id != current_sid
    with store.transaction():
        rows = store._fetch_all(
            sa.select(_s.session_id)
            .where(_s.user_id == user_id, other, _s.revoked_at.is_(None)))
        store._execute(
            sa.update(tables.refresh_tokens)
            .where(_rt.user_id == user_id, _rt.revoked_at.is_(None),
                   sa.or_(_rt.session_id.is_(None), of_other))
            .values(revoked_at=now))
        store._execute(
            sa.update(tables.auth_sessions)
            .where(_s.user_id == user_id, other, _s.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason))
    _auth_cache.invalidate_all_sessions()
    return len(rows)

def revoke_all_sessions(user_id: str, reason: str) -> None:
    if reason not in REVOKE_REASONS:
        raise ValueError("invalid revoke reason")
    store, now = get_store(), now_iso()
    with store.transaction():
        store._execute(
            sa.update(tables.refresh_tokens).where(_rt.user_id == user_id, _rt.revoked_at.is_(None))
            .values(revoked_at=now))
        store._execute(
            sa.update(tables.auth_sessions).where(_s.user_id == user_id, _s.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason))
    _auth_cache.invalidate_all_sessions()
