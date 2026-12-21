"""Lock keys and ranks, holder kinds, errors and outcomes, and the records of held locks.

Moved out of ``manager`` unchanged; ``manager`` imports these names back, so
``from flowgate.infra.git.locks.manager import lock_key`` keeps working.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Callable, Optional


# ── keys and ranks ──────────────────────────────────────────

RANK = {"P": 1, "G": 2, "W": 3, "B": 4, "R": 5, "M": 6}

# Holder kinds whose G/P/R/W/B hold is long (heartbeated). Everything else is short.
_LONG_G_KINDS = {"selfcheck", "tr2_apply", "run_prepare"}


# resource_lock.holder_kind has a CHECK (migration 132; 140 replaced 'bundle' with 'run_prepare').
# A caller-side kind outside it keeps its own meaning for the hold class and the freeze guard, and
# is stored as the nearest listed kind (otherwise a finalize G can be refused by the CHECK).
STORED_HOLDER_KINDS = frozenset((
    "selfcheck", "run_prepare", "tr2_apply", "source_mutation", "tr_commit", "time_machine", "tr_conflict",
    "approval_freeze", "publish", "worktree_provision", "worktree_cleanup", "base_mutation",
    "branch_meta", "branch_merge", "archive", "rerere", "merge_resolve", "review_action",
    "project_provision", "sweeper", "legacy_bridge"))
_STORED_AS = {
    "finalize": "publish", "approval_retry": "review_action", "dispose": "worktree_cleanup",
    "sweep": "sweeper", "work_base_confirm": "source_mutation", "initial_sync": "worktree_provision",
}


def stored_holder_kind(holder_kind: str) -> str:
    if holder_kind in STORED_HOLDER_KINDS:
        return holder_kind
    return _STORED_AS.get(holder_kind, "review_action")


def default_hold_class(domain: str, holder_kind: str) -> str:
    if domain == "M":
        return "short"
    if domain in ("R", "P"):
        return "long"
    if domain == "G" and holder_kind in _LONG_G_KINDS:
        return "long"
    if domain in ("W", "B") and holder_kind == "publish":
        return "long"
    return "short"


def _escape(component: str) -> str:
    return component.replace("\\", "\\\\").replace("\x1f", "\\u001f")


def normalize_target(target_key: Optional[str]) -> str:
    t = (target_key or "").strip()
    if not t:
        raise LockProgramError("empty_target_key")
    return t.lower() if os.name == "nt" else t


def lock_key(domain: str, project_id: str, group_id: Optional[str] = None,
             target_key: Optional[str] = None) -> str:
    """Lock key: domain + ':' + sha256 of the escaped scope. Always 66 chars."""
    if domain == "G":
        if not group_id:
            raise LockProgramError("g_without_group")
        scope = [project_id, group_id]
    elif domain == "W":
        scope = [project_id, normalize_target(target_key)]
    elif domain in ("P", "B", "R", "M"):
        scope = [project_id]
    else:
        raise LockProgramError("unknown_domain")
    canonical = "\x1f".join(_escape(str(c)) for c in scope)
    return domain + ":" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── errors and outcomes ──────────────────────────────────────────────────────

class LockProgramError(RuntimeError):
    """A caller bug: never a retry target, surfaces as 5xx."""

    def __init__(self, code: str, **details):
        super().__init__(code)
        self.code = code
        self.details = details


ACQUIRED = "acquired"
BUSY = "busy"
RECOVERY_REQUIRED = "recovery_required"
STORE_ERROR = "store_error"
GROUP_FROZEN = "group_frozen"
_RETRY_WHILE_WAITING = (BUSY,)


@dataclass
class LockOutcome:
    kind: str
    lock_key: Optional[str] = None
    lock_epoch: Optional[str] = None
    reentrant: bool = False
    blocker: Optional[dict] = None
    cause: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.kind == ACQUIRED


def blocker_from(row: Optional[dict]) -> Optional[dict]:
    if not row:
        return None
    return {key: row.get(key) for key in (
        "domain", "project_id", "group_id", "target_key", "holder_kind", "holder_ctx_id",
        "instance_id", "acquired_at", "hold_class", "protected", "protect_reason")}


# ── execution context ────────────────────────────────────────────────

@dataclass
class Held:
    lock_key: str
    domain: str
    project_id: str
    group_id: Optional[str]
    target_key: Optional[str]
    lock_epoch: str
    hold_class: str
    count: int = 1
    lost: bool = False
    heartbeat_failures: int = 0


@dataclass(eq=False)
class ExecutionContext:
    ctx_id: str
    kind: str
    job_id: Optional[str] = None
    held: list = field(default_factory=list)
    lock_lost: bool = False
    on_lock_lost: Optional[Callable[["ExecutionContext", Held], None]] = None

    def find_held(self, key: str) -> Optional[Held]:
        for h in self.held:
            if h.lock_key == key:
                return h
        return None
