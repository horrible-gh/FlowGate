"""tokens table CRUD."""
from __future__ import annotations

import json as _json
import uuid as _uuid
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import after_commit, get_store, now_iso, iso_days_ago
from flowgate.shared import locale as request_locale

_t = tables.tokens.c


def _token_cache():
    """The short-lived hash -> row cache, or None when it is unavailable.

    Imported lazily for the same reason as db/users.py: `flow_gate.auth.__init__`
    pulls in middleware and auth_api, which import db modules back, so a
    module-level import here would be a cycle at package-init time.
    """
    try:
        from flowgate.account.identity.auth import cache as auth_cache
    except Exception:
        return None
    return auth_cache.token_cache()


def _invalidate_token_cache() -> None:
    """A tokens row changed; drop the cached lookups.

    Called from every write path in this module so the cache can never keep a
    consumed or revoked token alive: single-use enforcement stays exact and the
    TTL is only a backstop for writers outside this process.
    """
    try:
        from flowgate.account.identity.auth import cache as auth_cache
    except Exception:
        return
    auth_cache.invalidate_tokens()


def _dump_auto_approve_item_seqs(value: Any) -> Optional[str]:
    """Serialize the N/T auto-approve item_seq selection for storage.

    A positive-int list -> a JSON array TEXT; empty/None -> NULL ("no selection", same
    meaning as an empty list). Round-trips with :func:`_load_auto_approve_item_seqs`.
    """
    if not value:
        return None
    try:
        return _json.dumps([int(v) for v in value])
    except (TypeError, ValueError):
        return None


def _load_auto_approve_item_seqs(value: Any) -> list:
    """Deserialize the stored JSON-text item_seq list back to a Python list.

    Defensive like ai_invoke_paused_chains.load_json_map: a missing/corrupt value degrades
    to an empty list (== "no selection") rather than raising, so a damaged row cannot break
    a token read.
    """
    if not value:
        return []
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        parsed = _json.loads(value)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _decode_row(row: Optional[dict]) -> Optional[dict]:
    """Read-path hook: turn the stored JSON-text column back into a list and fold a stored language to
    ko / en / ja (the row itself is not rewritten). Every SELECT * in this module funnels through here."""
    if row is None:
        return None
    if "continuation_locale" in row:
        row["continuation_locale"] = request_locale.normalize_stored(row["continuation_locale"])
    row["continuation_auto_approve_item_seqs"] = _load_auto_approve_item_seqs(
        row.get("continuation_auto_approve_item_seqs")
    )
    return row


def get_by_id(token_id: str) -> Optional[dict]:
    return _decode_row(get_store()._fetch_one(sa.select(tables.tokens).where(_t.token_id == token_id)))


def get_by_hash(token_hash: str) -> Optional[dict]:
    """Look up a token by its peppered hash — the per-request auth query.

    this ran once for every authenticated call (the log shows
    the same hash re-read 10+ times while the explorer loads), each one taking a
    connection out of the pool the same request then needs for its real work.
    Cached like the other auth lookups (auth/auth_cache.py); every writer in this
    module invalidates, so a consumed/revoked token is never served from here.
    """
    cache = _token_cache()
    if cache is None:
        return _decode_row(get_store()._fetch_one(sa.select(tables.tokens).where(_t.hash == token_hash)))
    row = cache.get_or_load(
        token_hash,
        lambda: get_store()._fetch_one(sa.select(tables.tokens).where(_t.hash == token_hash)),
    )
    # Hand out a copy: token_service.verify() rewrites scratch_dir on the record
    # it returns, and callers add their own keys. Without this the cached dict
    # would accumulate every caller's mutations and serve them to the next
    # request.
    return _decode_row(dict(row) if row is not None else None)


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    store._execute(sa.insert(tables.tokens).values(
        token_id=data["token_id"], hash=data["hash"], pepper_id=data["pepper_id"],
        project=data["project"], group_id=data.get("group_id"), doc_ref=data.get("doc_ref"),
        action_scope=data["action_scope"], issued_to=data["issued_to"],
        created_at=data["created_at"], expires_at=data["expires_at"],
        consumed_at=data.get("consumed_at"), revoked_at=data.get("revoked_at"),
        scratch_dir=data.get("scratch_dir"),
        # Continuous work (migration 050). NULL/0 for ordinary tokens.
        continuation_target_seq=data.get("continuation_target_seq"),
        continuation_review_mode=1 if data.get("continuation_review_mode") else 0,
        # Chosen locale carried across the unmanned self-chain (the earlier change / migration
        # 051). NULL for ordinary + legacy continuation tokens → header/ko fallback.
        continuation_locale=data.get("continuation_locale"),
        merge_id=data.get("merge_id"),
        continuation_instruction_mode=data.get("continuation_instruction_mode"),
        provider_id=data.get("provider_id"),
        ai_run_id=data.get("ai_run_id"),
        # per-item_seq N/T auto-approve selection (migration 078).
        # NULL/[] for every non-ai_direct or selection-less continuation token.
        continuation_auto_approve_item_seqs=_dump_auto_approve_item_seqs(
            data.get("continuation_auto_approve_item_seqs")),
        failure_origin_target_run_id=data.get("failure_origin_target_run_id"),
        failure_origin_before_marker=data.get("failure_origin_before_marker"),
        # capability fixed at issue time for
        # a chat (CH) token -- "read"/"read_write"/NULL (legacy or non-CH).
        source_access=data.get("source_access"),
        # (migration 185): "execute" only for a chat token issued in
        # execute mode -- commands allowed, source_access stays "read". NULL otherwise.
        command_access=data.get("command_access"),
        # (migration 225): the screen a chat AI call was made from -- "mobile" / "desktop", NULL when not
        # told. Fixed at issue time (flowgate.account.identity.tokens.client_device).
        client_device=data.get("client_device"),
    ))
    _invalidate_token_cache()
    return get_by_id(data["token_id"])  # type: ignore[return-value]


def consume(token_id: str) -> Optional[dict]:
    """Record consumed_at = now()."""
    store = get_store()
    store._execute(
        sa.update(tables.tokens).where(_t.token_id == token_id, _t.consumed_at.is_(None))
        .values(consumed_at=now_iso()))
    _invalidate_token_cache()
    return get_by_id(token_id)


def consume_claim(token_id: str) -> bool:
    """CAS-consume: True only when THIS call flipped consumed_at NULL -> now.

    Same guarded statement as :func:`consume`, read through
    ``FlowGateStore._execute_affected`` so the caller learns whether it won. consume()
    cannot answer that: it re-reads the row afterwards, and a row consumed a
    millisecond earlier by a competing request looks exactly like one this call
    consumed itself. A single guarded UPDATE is atomic against every other writer
    regardless of process boundary (the db_tokens.revoke precedent),
    so exactly one concurrent caller can ever see True.

    the review path claims its token this way *inside* the same
    transaction that stores the review, which is what makes "one submission = one
    review row + one consumed token" hold under a retry or a double submit.
    """
    affected = get_store()._execute_affected(
        sa.update(tables.tokens).where(_t.token_id == token_id, _t.consumed_at.is_(None))
        .values(consumed_at=now_iso()))
    _invalidate_token_cache()
    return affected > 0


def set_source_access(token_id: str, source_access: str, chat_mode: Optional[str] = None) -> None:
    """Fix up ``tokens.source_access`` (and ``chat_mode``) after a deferred edit_once claim resolves it.

    : the claim CAS's ``one_shot_token_id`` has an FK to
    ``tokens(token_id)``, so the token row has to exist before the claim can reference
    it -- token_service.issue() therefore inserts the row with a conservative "read"
    placeholder first and calls this only when the claim actually won, still inside the
    same transaction the INSERT belongs to. No reader outside that transaction can ever
    observe the placeholder, so "fixed at issue time" holds from any other
    caller's point of view even though this is technically a second write to the column.
    Never called once issuance has returned.
    """
    get_store()._execute(
        sa.update(tables.tokens).where(_t.token_id == token_id)
        .values(source_access=source_access, chat_mode=chat_mode))
    _invalidate_token_cache()


# Tokens that may still do more than the mode they are narrowed to (flowgate.account.identity.tokens.chat_mode).
_WIDER_THAN = {
    "read_only": "(source_access = 'read_write' OR command_access = 'execute') "
                 "AND COALESCE(chat_mode, '') <> 'read_only'",
    "execute": "source_access = 'read_write' "
               "AND COALESCE(chat_mode, '') NOT IN ('read_only', 'execute', 'edit_once_held')",
}
_OPEN_CHAT_OF_USER = ("issued_to = ? AND project = ? AND group_id = ? AND action_scope = 'chat' "
                      "AND consumed_at IS NULL AND revoked_at IS NULL")
# A copied mention: its AI works outside FlowGate, so its token belongs to no run.
_COPIED = "ai_run_id IS NULL"


def _narrowed() -> None:
    """Drop the cached rows now and once more after the commit: a lookup between the two may have cached the old row."""
    _invalidate_token_cache()
    after_commit(_invalidate_token_cache)


def narrow_chat_grants(user_id: str, project_id: str, group_id: str, mode: str) -> list[str]:
    """The user now shows ``mode`` for the Flow: no open chat token of theirs there may do more than it.

    Returns the AI runs working under that narrowed mode. A mode that is not narrower than an edit changes nothing."""
    if mode not in _WIDER_THAN:
        return []
    owner = [user_id, project_id, group_id]
    get_store()._execute(
        f"UPDATE tokens SET chat_mode = ? WHERE {_OPEN_CHAT_OF_USER} AND {_WIDER_THAN[mode]}", [mode, *owner])
    _narrowed()
    rows = get_store()._fetch_all(
        f"SELECT ai_run_id FROM tokens WHERE {_OPEN_CHAT_OF_USER} AND chat_mode = ? AND ai_run_id IS NOT NULL",
        [*owner, mode])
    return [str(row["ai_run_id"]) for row in rows]


def narrow_copied_chats(user_id: str, project_id: str, group_id: str, doc_id: str, mode: str) -> None:
    """The screen of the conversation shows ``mode``: no copied mention of this user there may do more than it."""
    if mode in _WIDER_THAN:
        get_store()._execute(
            f"UPDATE tokens SET chat_mode = ? WHERE {_OPEN_CHAT_OF_USER} AND doc_ref = ? AND {_COPIED} "
            f"AND {_WIDER_THAN[mode]}", [mode, user_id, project_id, group_id, doc_id])
        _narrowed()


def hold_copied_chats(group_id: str) -> list[dict]:
    """A card holds the Flow: every copied chat mention in it only reads from now on, also once the card is done. A
    call of an AI run is left to its run. An edit-once keeps its name (``chat_mode.EDIT_ONCE_HELD``).

    Returns whose mentions could do more until now (``issued_to``, ``project``)."""
    wider = (f"WHERE group_id = ? AND action_scope = 'chat' AND {_COPIED} AND consumed_at IS NULL "
             f"AND revoked_at IS NULL AND {_WIDER_THAN['read_only']} AND COALESCE(chat_mode, '') <> 'edit_once_held'")
    owners = get_store()._fetch_all(f"SELECT DISTINCT issued_to, project FROM tokens {wider}", [group_id])
    if owners:
        get_store()._execute(
            "UPDATE tokens SET chat_mode = "
            f"CASE WHEN chat_mode = 'edit_once' THEN 'edit_once_held' ELSE 'read_only' END {wider}", [group_id])
        _narrowed()
    return owners


def end_chat_grant(token_id: str) -> Optional[dict]:
    """The chat call of this token is over (answered, cancelled, failed): it may only read from now on.

    Returns the row as it was when this call narrowed it, None when there was nothing left to narrow."""
    before = get_by_id(token_id)
    if before is None or before.get("action_scope") != "chat":
        return None
    affected = get_store()._execute_affected(
        "UPDATE tokens SET chat_mode = 'read_only' WHERE token_id = ? AND consumed_at IS NULL AND revoked_at IS NULL "
        f"AND {_WIDER_THAN['read_only']}", [token_id])
    _narrowed()
    return before if affected else None


def open_chat_grants(user_id: str, project_id: str, group_id: str, doc_id: str) -> list[dict]:
    """What the open chat tokens of this user in the conversation were issued with and work in now, each with the AI
    run it belongs to (NULL: a copied mention)."""
    return get_store()._fetch_all(
        f"SELECT ai_run_id, source_access, command_access, chat_mode FROM tokens WHERE {_OPEN_CHAT_OF_USER} "
        "AND doc_ref = ? AND expires_at > ?", [user_id, project_id, group_id, doc_id, now_iso()])


def increment_dry_run(token_id: str) -> None:
    """Atomically bump the per-token dry-run attempt counter (dry-run).

    Single-statement read-modify-write (`= dry_run_count + 1`) so concurrent dry-runs
    can't lose an update. Returns nothing: the handler already holds the post-increment
    value as `cnt + 1` (no re-SELECT needed).
    """
    get_store()._execute(
        sa.update(tables.tokens).where(_t.token_id == token_id).values(dry_run_count=_t.dry_run_count + 1))
    _invalidate_token_cache()


def revoke(token_id: str, claim: Optional[str] = None) -> Optional[dict]:
    """Record revoked_at = now(), stamping a per-call claim marker atomically.

    review: the guarded UPDATE can only ever apply once per
    token_id, and a single UPDATE statement is atomic against every other
    writer regardless of process boundary -- so when two different processes
    race this call against the same active token_id, only one caller's
    ``claim`` value can land in ``revoke_claim``, decided by the DB engine
    itself. The caller (token_service.revoke) compares the returned row's
    ``revoke_claim`` against the value it passed in to learn whether it was
    the one who actually caused the transition, without needing rowcount
    (which this store does not expose -- see FlowGateStore._execute).
    ``claim`` defaults to a fresh UUID for call sites that only care about the
    revoked_at side effect.

    review: the guard also requires ``consumed_at IS NULL``.
    ``WHERE revoked_at IS NULL`` alone only protects against a second revoke --
    it says nothing about a token that was consumed in between the caller's
    query (token_service.revoke's db_tokens.get_by_id read) and this UPDATE.
    Without the consumed_at predicate, that race would still flip
    revoked_at/revoke_claim on an already-consumed token, and the caller would
    then (wrongly) record a token_revoked event for a consumed-then-revoked
    token, which the earlier implementation forbids: a consumed token must never be revoked after
    the fact, and an event is only emitted for a genuine active->revoked
    transition. Adding the predicate here means the same single atomic
    statement decides both "not already revoked" and "not already consumed" --
    no separate consumed_at check can itself race the UPDATE.
    """
    if claim is None:
        claim = _uuid.uuid4().hex
    store = get_store()
    store._execute(
        sa.update(tables.tokens)
        .where(_t.token_id == token_id, _t.revoked_at.is_(None), _t.consumed_at.is_(None))
        .values(revoked_at=now_iso(), revoke_claim=claim))
    _invalidate_token_cache()
    return get_by_id(token_id)


def delete_expired(days_grace: int = 30) -> int:
    """Hard-delete tokens after days_grace days have passed since expiration."""
    store = get_store()
    # Compute the cutoff in Python and bind it: portable across SQLite/MySQL/PostgreSQL
    # and matches the JST ISO format stored in expires_at.
    store._execute(sa.delete(tables.tokens).where(_t.expires_at < iso_days_ago(days_grace)))
    _invalidate_token_cache()
    return 0  # rowcount is not exposed; for logging


def list_expired_for_purge(days_grace: int = 30) -> list[dict]:
    """Candidates only; callers must prove scratch cleanup before deleting a row."""
    return [_decode_row(row) for row in get_store()._fetch_all(
        sa.select(tables.tokens).where(_t.expires_at < iso_days_ago(days_grace)).order_by(_t.token_id))]


def delete_expired_one(token_id: str, days_grace: int = 30) -> None:
    """Purge one rechecked candidate after its filesystem path is absent."""
    get_store()._execute(
        sa.delete(tables.tokens).where(_t.token_id == token_id, _t.expires_at < iso_days_ago(days_grace)))
    _invalidate_token_cache()


def count_by_date_prefix(date_str: str) -> int:
    """Count records where token_id LIKE 'tok_<date>_%' (for token_id numbering)."""
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.tokens)
        .where(_t.token_id.like(f"tok_{date_str}_%")))
    return row["cnt"] if row else 0


def get_latest_consumed_by_scope_doc_ref(action_scope: str, doc_ref: str) -> Optional[dict]:
    """Latest consumed token for (action_scope, doc_ref).

    Chain detection for server-run tests: a consumed test_run token whose
    continuation_target_seq is non-NULL marks its run as an unmanned-chain run, which is
    what authorizes the auto-assembled TSR's auto-approve. Persisted on the token row, so
    the signal survives a server restart between run start and TSR assembly.
    """
    of_document = sa.null() if doc_ref is None else _t.doc_ref == doc_ref    # ``== None`` would be IS NULL
    return _decode_row(get_store()._fetch_one(
        sa.select(tables.tokens)
        .where(of_document, _t.action_scope == action_scope, _t.consumed_at.is_not(None))
        .order_by(_t.consumed_at.desc(), _t.token_id.desc()).limit(1)))


def get_unconsumed_by_doc_ref(doc_ref: str) -> Optional[dict]:
    """Return an active next-document token for the given doc_ref."""
    # Bind the current time as a JST ISO string (same format as the stored
    # expires_at) instead of the SQLite-only strftime('now'); portable + also
    # fixes the prior format mismatch (stored +09:00 vs. the old UTC 'Z').
    of_document = sa.null() if doc_ref is None else _t.doc_ref == doc_ref    # ``== None`` would be IS NULL
    return get_store()._fetch_one(
        sa.select(_t.token_id)
        .where(of_document, _t.action_scope == 'new', _t.consumed_at.is_(None),
               _t.revoked_at.is_(None), _t.expires_at > now_iso())
        .limit(1))
