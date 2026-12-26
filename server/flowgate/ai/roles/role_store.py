"""Account role defaults, card role slots and card init state.

Migration 163: ``user_ai_role_defaults``, ``graph_node_role_slots``, ``graph_node_role_init``.

- An account row means setup completed. Its three values are written by one statement
  and ``setup_completed_at`` only by the INSERT, so the first completion time stays when two first saves
  race; the last commit decides the values. A transaction-level failure (lock, deadlock) runs the save again,
  three attempts in all.
- A slot row is the role's explicit marker. There is exactly one DELETE statement: the
  replace (the same key is inserted again at once).
- An init row is the card's init state; no row = ``LEGACY``. It only moves
  ``pending_init -> initialized``.
- Slot and init writes run inside the caller's Flow guard; when one changed something the caller moves the card
  settings version once (``card_settings.repository.bump_version``) in the same transaction.
- No AI id column references ``ai_providers``: a deleted AI keeps its original id and name snapshot.
- Nothing here reads or writes ``graph_node_settings``.
- Migration 166: ``first_setup`` is the source of a slot written by the
  account's first AI setup applied to every AI-settings card of one Flow (``first_setup.apply``). One
  ``ai_role_setup_requests`` row per applied request (account, request id) keeps its answer: the same request sent again
  answers it and writes nothing. Its rows are only inserted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Mapping, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, in_transaction, is_transient_failure
from flowgate.infra.db.dialect import MYSQL

ACCOUNT_TABLE = "user_ai_role_defaults"
SLOT_TABLE = "graph_node_role_slots"
INIT_TABLE = "graph_node_role_init"
SETUP_REQUEST_TABLE = "ai_role_setup_requests"     # migration 166

_d = tables.user_ai_role_defaults.c
_s = tables.graph_node_role_slots.c
_n = tables.graph_node_role_init.c
_q = tables.ai_role_setup_requests.c

ROLES = ("instruction", "execution", "review")
ASSIGNED, NOT_USED = "assigned", "not_used"
FIRST_SETUP = "first_setup"     # the first AI setup's bulk apply (migration 166)
SLOT_SOURCES = ("creation_copy", "wp_plan", "pending_fill", "card_explicit", FIRST_SETUP)
PENDING_INIT, INITIALIZED = "pending_init", "initialized"
NAME_SNAPSHOT_MAX = 100          # The AI name limit (ai_settings_service.NAME_MAX)
ACCOUNT_SAVE_ATTEMPTS = 3        # First attempt included

_ACCOUNT_VALUE_COLUMNS = tuple(f"{role}_{part}" for role in ROLES for part in ("kind", "provider_id", "provider_name"))
_SLOT_COLUMNS = (_s.role, _s.kind, _s.provider_id, _s.provider_name, _s.source, _s.set_by, _s.set_at)


class AccountRolesWriteError(RuntimeError):
    """The account's three values were not stored (nothing was written)."""


@dataclass(frozen=True)
class RoleValue:
    """One role's value: an account role value or the value part of a card role slot."""
    kind: str                                  # ASSIGNED | NOT_USED
    provider_id: Optional[str] = None          # ASSIGNED only; kept as it is when the AI is deleted
    provider_name: Optional[str] = None        # name snapshot when the value was set (None = none)


@dataclass(frozen=True)
class AccountRoles:
    """Account roles: the row exists = setup completed."""
    values: Mapping[str, RoleValue]            # instruction / execution / review
    setup_completed_at: str
    updated_at: str


@dataclass(frozen=True)
class RoleSlot:
    """Role slot of one role of one card."""
    role: str
    value: RoleValue
    source: str                                # SLOT_SOURCES
    set_by: Optional[str]                      # None = SYSTEM (pending_fill only)
    set_at: str


@dataclass(frozen=True)
class CardInit:
    """Card initialization state (no row = LEGACY)."""
    state: str                                 # PENDING_INIT | INITIALIZED
    creator_id: Optional[str]
    created_at: str
    initialized_at: Optional[str]


def _now() -> str:
    """ISO 8601 UTC with milliseconds, like the other Graph rows (``card_settings.repository._now``)."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def name_snapshot(name: Optional[str]) -> Optional[str]:
    """The name is a display aid (the id identifies the AI), so a longer one keeps its first 100 chars."""
    if name is None:
        return None
    return str(name)[:NAME_SNAPSHOT_MAX]


def available() -> bool:
    """False until migration 163 is applied (all three tables): the role feature is off."""
    store = get_store()
    return all(store.table_exists(name) for name in (ACCOUNT_TABLE, SLOT_TABLE, INIT_TABLE))


# ── account role defaults ─────────────────────────────────────────

def _account_from_row(row: Optional[dict]) -> Optional[AccountRoles]:
    if not row:
        return None
    values = {role: RoleValue(row[f"{role}_kind"], row[f"{role}_provider_id"], row[f"{role}_provider_name"])
              for role in ROLES}
    return AccountRoles(values, row["setup_completed_at"], row["updated_at"])


def account_roles(user_id: str) -> Optional[AccountRoles]:
    """None = no row = the account has not completed setup (every role UNSET)."""
    return _account_from_row(get_store()._fetch_one(
        sa.select(tables.user_ai_role_defaults).where(_d.user_id == user_id)))


def _account_params(values: Mapping[str, RoleValue]) -> list:
    missing = [role for role in ROLES if role not in values]
    if missing:
        raise ValueError(f"account roles need all three values, missing {missing}")
    params: list = []
    for role in ROLES:
        value = values[role]
        params += [value.kind, value.provider_id, name_snapshot(value.provider_name)]
    return params


def _locked_account_row(store, user_id: str) -> Optional[dict]:
    """The committed row after a lost first insert (MySQL REPEATABLE READ needs a locking read)."""
    sql = "SELECT * FROM user_ai_role_defaults WHERE user_id = ?"
    if store.dialect == MYSQL:
        sql += " FOR UPDATE"
    return store._fetch_one(sql, [user_id])


def _update_account(store, user_id: str, account: Mapping, at: str) -> bool:
    return store._execute_affected(
        sa.update(tables.user_ai_role_defaults).where(_d.user_id == user_id)
        .values(instruction_kind=account["instruction_kind"],
                instruction_provider_id=account["instruction_provider_id"],
                instruction_provider_name=account["instruction_provider_name"],
                execution_kind=account["execution_kind"],
                execution_provider_id=account["execution_provider_id"],
                execution_provider_name=account["execution_provider_name"],
                review_kind=account["review_kind"],
                review_provider_id=account["review_provider_id"],
                review_provider_name=account["review_provider_name"],
                updated_at=at)) == 1


def _insert_account(store, user_id: str, account: Mapping, at: str) -> bool:
    return store.insert_isolated(
        sa.insert(tables.user_ai_role_defaults)
        .values(user_id=user_id,
                instruction_kind=account["instruction_kind"],
                instruction_provider_id=account["instruction_provider_id"],
                instruction_provider_name=account["instruction_provider_name"],
                execution_kind=account["execution_kind"],
                execution_provider_id=account["execution_provider_id"],
                execution_provider_name=account["execution_provider_name"],
                review_kind=account["review_kind"],
                review_provider_id=account["review_provider_id"],
                review_provider_name=account["review_provider_name"],
                setup_completed_at=at, updated_at=at),
        None, "fg_uard_ins")


def _save_account_once(store, user_id: str, params: list, at: str) -> None:
    account = dict(zip(_ACCOUNT_VALUE_COLUMNS, params))
    if _update_account(store, user_id, account, at):          # ① a row was there
        return
    if _insert_account(store, user_id, account, at):          # ② first save
        return
    if _update_account(store, user_id, account, at):          # ③ lost the first save
        return
    # MySQL counts changed rows only: a row that already holds exactly these values reports 0. Anything else
    # (no row after a unique violation, other values) is a failed save.
    row = _locked_account_row(store, user_id)
    if row is None or [row[column] for column in _ACCOUNT_VALUE_COLUMNS] != params:
        raise AccountRolesWriteError("account role values were not stored")


def save_account_roles(user_id: str, values: Mapping[str, RoleValue], now: Optional[str] = None) -> AccountRoles:
    """Store the account's three role values at once and return the stored row.

    The service validated the values; the CHECKs are the last line. Its own transaction, run again
    on a lock / deadlock failure up to ``ACCOUNT_SAVE_ATTEMPTS`` times. Inside a caller's transaction there is
    one attempt and its failure is the caller's.
    """
    params = _account_params(values)
    store = get_store()
    if in_transaction():
        _save_account_once(store, user_id, params, now or _now())
        stored = account_roles(user_id)
        if stored is None:
            raise AccountRolesWriteError("account role values were not stored")
        return stored
    failure: Optional[BaseException] = None
    for _attempt in range(ACCOUNT_SAVE_ATTEMPTS):
        try:
            with store.transaction():
                _save_account_once(store, user_id, params, now or _now())
                stored = account_roles(user_id)
            if stored is None:
                raise AccountRolesWriteError("account role values were not stored")
            return stored
        except Exception as exc:
            if not is_transient_failure(exc):
                raise
            failure = exc
    raise AccountRolesWriteError("account role values were not stored after retries") from failure


# ── card role slots ──────────────────────────────────────────

def _slot_from_row(row: dict) -> RoleSlot:
    return RoleSlot(row["role"], RoleValue(row["kind"], row["provider_id"], row["provider_name"]),
                    row["source"], row["set_by"], row["set_at"])


def slots(flow_id: str, node_key: str) -> dict[str, RoleSlot]:
    """``role -> RoleSlot`` of one card (a missing role = no marker)."""
    found = get_store()._fetch_all(
        sa.select(*_SLOT_COLUMNS).where(_s.group_id == flow_id, _s.node_key == node_key))
    return {row["role"]: _slot_from_row(row) for row in found or []}


def write_slot(flow_id: str, node_key: str, slot: RoleSlot) -> bool:
    """Replace one role's slot (delete + insert, the same statements on every dialect), inside the caller's
    Flow guard. True when the stored value, source or setter changed (the caller then moves the version)."""
    store = get_store()
    before = slots(flow_id, node_key).get(slot.role)
    value = slot.value
    store._execute(sa.delete(tables.graph_node_role_slots)
                   .where(_s.group_id == flow_id, _s.node_key == node_key, _s.role == slot.role))
    store._execute(sa.insert(tables.graph_node_role_slots).values(
        group_id=flow_id, node_key=node_key, role=slot.role, kind=value.kind, provider_id=value.provider_id,
        provider_name=name_snapshot(value.provider_name), source=slot.source, set_by=slot.set_by,
        set_at=slot.set_at))
    stored = RoleValue(value.kind, value.provider_id, name_snapshot(value.provider_name))
    return before is None or (before.value, before.source, before.set_by) != (stored, slot.source, slot.set_by)


# ── card init state ──────────────────────────────────────────

def card_init(flow_id: str, node_key: str) -> Optional[CardInit]:
    """None = no row = LEGACY."""
    row = get_store()._fetch_one(
        sa.select(_n.state, _n.creator_id, _n.created_at, _n.initialized_at)
        .where(_n.group_id == flow_id, _n.node_key == node_key))
    if not row:
        return None
    return CardInit(row["state"], row["creator_id"], row["created_at"], row["initialized_at"])


def create_card_init(flow_id: str, node_key: str, state: str, creator_id: Optional[str],
                     now: Optional[str] = None) -> CardInit:
    """The card's first init row (new card, WP deploy, or a LEGACY card becoming ``initialized``). The
    primary key refuses a second row."""
    at = now or _now()
    initialized_at = at if state == INITIALIZED else None
    get_store()._execute(sa.insert(tables.graph_node_role_init).values(
        group_id=flow_id, node_key=node_key, state=state, creator_id=creator_id, created_at=at,
        initialized_at=initialized_at))
    return CardInit(state, creator_id, at, initialized_at)


def mark_initialized(flow_id: str, node_key: str, now: Optional[str] = None) -> bool:
    """``pending_init -> initialized``, the only state change (``creator_id`` stays). True when it moved."""
    return get_store()._execute_affected(
        sa.update(tables.graph_node_role_init)
        .where(_n.group_id == flow_id, _n.node_key == node_key, _n.state == 'pending_init')
        .values(state='initialized', initialized_at=now or _now())) > 0


# ── first setup requests (rework, migration 166) ─────────────────────────

def setup_requests_available() -> bool:
    """False until migration 166 is applied: the first setup's bulk apply is off (its slot source is refused too)."""
    return get_store().table_exists(SETUP_REQUEST_TABLE)


def setup_request(user_id: str, request_id: str) -> Optional[dict]:
    """The recorded answer of the account's first-setup request ``request_id`` (None = never applied)."""
    row = get_store()._fetch_one(
        sa.select(_q.flow_id, _q.result_json, _q.created_at)
        .where(_q.user_id == user_id, _q.request_id == request_id))
    return dict(row) if row else None


def record_setup_request(user_id: str, request_id: str, flow_id: str, result_json: str,
                         now: Optional[str] = None) -> None:
    """Insert the applied request's answer inside the caller's transaction; the primary key refuses a second one."""
    get_store()._execute(sa.insert(tables.ai_role_setup_requests).values(
        user_id=user_id, request_id=request_id, flow_id=flow_id, result_json=result_json,
        created_at=now or _now()))
