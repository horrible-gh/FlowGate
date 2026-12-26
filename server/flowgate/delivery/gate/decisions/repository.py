"""Gate decision store (migration 158_gate_decision_persistence.sql; the design).

Tables: ``gate_decisions``, ``gate_decision_effects``, ``gate_archive_checkpoints``, ``gate_cleanup_records``.
Every write here runs inside the caller's Flow guard or the decision's own short DB transaction; this module takes
no lock and does no Git. What it keeps for the later cards:

- A decision is found by its request key (run, node, actor, request id) and is unique per attempt except a canceled
  one (``valid_attempt_key``: the attempt id while the decision counts, NULL once it is canceled). An abandoned
  decision keeps counting: nothing new can be decided in its attempt.
- A decision moves along ``TRANSITIONS`` only, each move compared with the decision version it was read at (a
  conditional update; 0 rows means somebody else moved it first). A terminal decision never changes its status
  again; only its links and the round-split flag (``ANNOTATIONS``) can still be set or cleared, by the Time Machine.
  The version moves with every change.
- Effects are one row per (decision, phase) and are updated in place by a retry, never added a second time.
- A checkpoint belongs to one decision and one archive id; the group id is not a key.
- Nothing is deleted. The tables have no REFERENCES to groups, runs or attempts, so a deleted run or Flow leaves the
  history in place.
"""
from __future__ import annotations

import json
import secrets
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.store.layout_store import utc_now_ms

DECISION_TABLE = "gate_decisions"
EFFECT_TABLE = "gate_decision_effects"
CHECKPOINT_TABLE = "gate_archive_checkpoints"
CLEANUP_TABLE = "gate_cleanup_records"

_dec = tables.gate_decisions.c
_eff = tables.gate_decision_effects.c
_chk = tables.gate_archive_checkpoints.c
_cln = tables.gate_cleanup_records.c
_req = tables.gate_decision_requests.c
_grp = tables.groups.c

CONFIRM, REJECT = "confirm", "reject"
(ACCEPTED, FAILED, RECOVERY_REQUIRED, SUCCEEDED, REJECTED, CANCELED, ABANDONED) = (
    "accepted", "failed", "recovery_required", "succeeded", "rejected", "canceled", "abandoned")
STATUSES = (ACCEPTED, FAILED, RECOVERY_REQUIRED, SUCCEEDED, REJECTED, CANCELED, ABANDONED)
# The decision holds its gate: no other decision, no settings change, no follow-up opening.
RESERVING = (ACCEPTED, FAILED, RECOVERY_REQUIRED)
TERMINAL = (SUCCEEDED, REJECTED, CANCELED, ABANDONED)
# A decision is born accepted (its job is queued), or already finished when no Git / archive work is needed
# (succeeded) or when it is a reject (rejected, at once).
# A pre-decision cancellation is terminal from birth; it never queues approval work.
BORN = (ACCEPTED, SUCCEEDED, REJECTED, CANCELED)
TRANSITIONS = {
    ACCEPTED: (FAILED, RECOVERY_REQUIRED, SUCCEEDED, CANCELED),
    FAILED: (ACCEPTED, RECOVERY_REQUIRED, SUCCEEDED, CANCELED),
    RECOVERY_REQUIRED: (ACCEPTED, FAILED, SUCCEEDED, ABANDONED),
}
CLOSE_EFFECTS_CONFIRMED, CLOSE_ABANDON = "effects_confirmed", "abandon"

PENDING, DONE, EFFECT_FAILED, UNKNOWN, SKIPPED = "pending", "succeeded", "failed", "unknown", "skipped"

_DECISION_INSERT = (
    "decision_id", "group_id", "run_id", "node_key", "attempt_id", "revision_no", "policy_version", "actor_user_id",
    "request_id", "request_fingerprint", "decision", "decision_comment", "status", "settings_version", "settings_json",
    "frozen_sha", "input_attempt_ref", "target_remote", "target_branch", "target_sha", "job_id",
    "previous_decision_id", "time_machine_ref", "accepted_at", "completed_at", "accept_wake", "accept_event_seq")
_DECISION_UPDATABLE = frozenset({
    "job_id", "last_error_code", "frozen_sha", "target_sha", "target_remote", "target_branch", "settings_json",
    "settings_version", "close_kind", "closed_by", "close_reason", "closed_at", "recovery_reset_required",
    "completed_at", "superseded_by_decision_id", "time_machine_ref"})
# What can still be written to a decision in a final status: the link to the decision that replaced it, the Time
# Machine reference and the round-split flag (cleared when the Time Machine has split the round).
ANNOTATIONS = frozenset({"superseded_by_decision_id", "time_machine_ref", "recovery_reset_required"})
_CHECKPOINT_COLUMNS = (
    "archive_id", "decision_id", "group_id", "run_id", "node_key", "attempt_id", "source_sha", "applied_sha",
    "ref_name", "applied_ref", "restore_info", "preserved_at")
_CLEANUP_COLUMNS = (
    "cleanup_id", "group_id", "run_id", "job_id", "branch_name", "end_head_sha", "basis_kind", "basis_ref",
    "basis_sha", "reachable", "keep_requested", "result", "result_reason", "evidence_json", "created_at")
_EFFECT_UPDATABLE = ("status", "target_ref", "sha_before", "sha_after", "evidence_json", "archive_id", "error_code",
                     "recovery_state", "recovery_ref", "reviewed_evidence_version")


class DecisionConflict(Exception):
    """An insert hit a unique key. ``reason``: ``request_key`` (the same request id again; ``existing`` is that
    decision) or ``attempt`` (another valid decision already holds the attempt; ``existing`` is it)."""

    def __init__(self, reason: str, existing: Optional[dict]):
        super().__init__(reason)
        self.reason = reason
        self.existing = existing


def available() -> bool:
    """False until migration 158 is applied."""
    return get_store().table_exists(DECISION_TABLE)


def new_decision_id() -> str:
    return "gdc_" + secrets.token_hex(13)             # 30 chars


def new_archive_id() -> str:
    return "gar_" + secrets.token_hex(13)


def new_cleanup_id() -> str:
    return "gcl_" + secrets.token_hex(13)


def _one(sql, params: Optional[list] = None) -> Optional[dict]:
    """``sql``: SQL text with its ``params``, or a SQLAlchemy statement, which holds its values."""
    row = get_store()._fetch_one(sql, params)
    return dict(row) if row else None


def _all(sql, params: Optional[list] = None) -> list[dict]:
    return [dict(r) for r in get_store()._fetch_all(sql, params) or []]


def _json(value: Any) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _decoded(row: Optional[dict], *names: str) -> Optional[dict]:
    if row is None:
        return None
    for name in names:
        raw = row.get(name)
        try:
            row[name.replace("_json", "")] = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            row[name.replace("_json", "")] = None
    return row


# ── decisions ────────────────────────────────────────────────────────────────

def _decision(row: Optional[dict]) -> Optional[dict]:
    row = _decoded(row, "settings_json")
    if row is not None:
        row["recovery_reset_required"] = bool(row.get("recovery_reset_required"))
    return row


def get(decision_id: str) -> Optional[dict]:
    if not available():
        return None
    return _decision(_one(sa.select(tables.gate_decisions).where(_dec.decision_id == decision_id)))


def by_request(run_id: str, node_key: str, actor_user_id: str, request_id: str) -> Optional[dict]:
    """The decision a request key made (the key is bound to the actor, run, node and request id)."""
    if not available():
        return None
    return _decision(_one(
        sa.select(tables.gate_decisions)
        .where(_dec.run_id == run_id, _dec.node_key == node_key, _dec.actor_user_id == actor_user_id,
               _dec.request_id == request_id)))


def valid_for_attempt(attempt_id: str) -> Optional[dict]:
    """The one decision that counts in an attempt (every status but canceled), or None."""
    if not available():
        return None
    # A missing value matches no row; ``== None`` would match the canceled decisions.
    held = sa.null() if attempt_id is None else _dec.valid_attempt_key == attempt_id
    return _decision(_one(sa.select(tables.gate_decisions).where(held)))


def reservation(run_id: str, node_key: str) -> Optional[dict]:
    """The decision that holds the gate right now (accepted, failed or recovery_required), or None."""
    if not available():
        return None
    return _decision(_one(
        sa.select(tables.gate_decisions)
        .where(_dec.run_id == run_id, _dec.node_key == node_key, _dec.status.in_(RESERVING))
        .order_by(_dec.accepted_at.desc(), _dec.decision_id.desc()).limit(1)))


def reservations_of_run(run_id: str) -> dict[str, dict]:
    """``{node key: decision}`` of every gate of the run held by a decision right now (accepted,
    failed or recovery_required). A reservation retains card ownership and prevents completion. the earlier implementation separates
    its LIVE/PARKED activity in run_hold: parked reservations permit run idle (NR §4.4)."""
    if not available():
        return {}
    rows = _all(sa.select(tables.gate_decisions).where(_dec.run_id == run_id, _dec.status.in_(RESERVING))
                .order_by(_dec.accepted_at, _dec.decision_id))
    return {r["node_key"]: _decision(r) for r in rows}


def reservations_of_group(group_id: str) -> list[dict]:
    """every decision of the group's gates and runs that holds its gate right now (accepted, failed or
    recovery_required), in acceptance order - unfinished publish work a group writer or the end cleanup must respect."""
    if not available():
        return []
    return [_decision(r) for r in _all(
        sa.select(tables.gate_decisions).where(_dec.group_id == group_id, _dec.status.in_(RESERVING))
        .order_by(_dec.accepted_at, _dec.decision_id))]


def snapshot_reservations(group_id: str) -> list[dict]:
    """the group's accepted publish work whose snapshot is not pinned yet - a confirm holding
    its gate with a job and no ``frozen_sha``. Until the job pins it, the group result writers (the attempt
    integration, the end cleanup) leave the group branch alone, so nothing integrated after the acceptance enters an
    earlier decision's snapshot."""
    return [row for row in reservations_of_group(group_id)
            if row["decision"] == CONFIRM and row.get("job_id") and not row.get("frozen_sha")]


def reset_required(group_id: str, node_key: str) -> Optional[dict]:
    """The abandoned decision that still asks for a Time Machine round split of this gate, or None."""
    if not available():
        return None
    return _decision(_one(
        sa.select(tables.gate_decisions)
        .where(_dec.group_id == group_id, _dec.node_key == node_key, _dec.recovery_reset_required == 1)
        .order_by(_dec.accepted_at.desc(), _dec.decision_id.desc()).limit(1)))


def of_node(group_id: str, node_key: str, *, after: Optional[tuple] = None, limit: Optional[int] = None) -> list[dict]:
    """The gate's decisions in decision order (accepted time, then id). ``after`` is the (accepted_at, decision_id)
    the page starts behind."""
    if not available():
        return []
    statement = sa.select(tables.gate_decisions).where(_dec.group_id == group_id, _dec.node_key == node_key)
    if after is not None:
        # A missing value fails only its own comparison: without an id, rows with a later time still match.
        later = sa.null() if after[0] is None else _dec.accepted_at > after[0]
        later_id = sa.null() if after[1] is None else _dec.decision_id > after[1]
        statement = statement.where(sa.or_(later, sa.and_(_dec.accepted_at == after[0], later_id)))
    statement = statement.order_by(_dec.accepted_at, _dec.decision_id)
    if limit is not None:
        statement = statement.limit(int(limit))
    return [_decision(r) for r in _all(statement)]


def decisions_of_run(group_id: str, run_id: str) -> list[dict]:
    """Current-run scope for Flow archive; historical successes cannot qualify a rerun."""
    if not available():
        return []
    return [_decision(r) for r in _all(
        sa.select(tables.gate_decisions).where(_dec.group_id == group_id, _dec.run_id == run_id)
        .order_by(_dec.accepted_at, _dec.decision_id)
    )]


def decisions_of_group(group_id: str) -> list[dict]:
    """every decision of every gate and round of a group, in decision order (the end cleanup
    reads the keep-branch requests of all of them, the design)."""
    if not available():
        return []
    return [_decision(r) for r in _all(
        sa.select(tables.gate_decisions).where(_dec.group_id == group_id)
        .order_by(_dec.accepted_at, _dec.decision_id))]


def insert_decision(row: dict) -> dict:
    """Store a new decision (``row``: the columns of ``_DECISION_INSERT``; ``decision_id`` and ``accepted_at`` are
    made when missing; ``settings`` may be a dict for ``settings_json``). Raises ``DecisionConflict`` when the
    request key was used before or another valid decision already holds the attempt (both are checked first; the
    unique indexes still decide a race)."""
    data = dict(row)
    if "settings" in data:
        data["settings_json"] = _json(data.pop("settings"))
    data.setdefault("decision_id", new_decision_id())
    data.setdefault("accepted_at", utc_now_ms())
    data.setdefault("status", ACCEPTED)
    if data["status"] not in BORN:
        raise ValueError(f"a decision is not born {data['status']}")
    if data["decision"] not in (CONFIRM, REJECT):
        raise ValueError("decision must be confirm or reject")
    if data["status"] in (SUCCEEDED, REJECTED, CANCELED):
        data.setdefault("completed_at", data["accepted_at"])
    same_request = by_request(data["run_id"], data["node_key"], data["actor_user_id"], data["request_id"])
    if same_request is not None:
        raise DecisionConflict("request_key", same_request)
    holder = valid_for_attempt(data["attempt_id"])
    if holder is not None:
        raise DecisionConflict("attempt", holder)
    values = {c: data[c] for c in _DECISION_INSERT if c in data}
    values["valid_attempt_key"] = None if data["status"] == CANCELED else data["attempt_id"]
    values["decision_version"] = 1
    values["updated_at"] = data["accepted_at"]
    try:
        get_store()._execute(sa.insert(tables.gate_decisions).values(values))
    except Exception:
        # Lost a race with the same key (the unique indexes decide): report who won when it can still be read.
        # A PostgreSQL unique violation aborts the caller's transaction, so the intake (a later card) runs this insert
        # as its own short transaction, like ``job_store.create_or_get_job``.
        same_request = by_request(data["run_id"], data["node_key"], data["actor_user_id"], data["request_id"])
        holder = valid_for_attempt(data["attempt_id"])
        if same_request is not None:
            raise DecisionConflict("request_key", same_request) from None
        if holder is not None:
            raise DecisionConflict("attempt", holder) from None
        raise
    return get(data["decision_id"])


def move(decision_id: str, expected_version: int, to_status: Optional[str] = None, **changes: Any) -> bool:
    """One conditional change of a decision: it must still be at ``expected_version`` and, for a status move, in a
    status ``TRANSITIONS`` allows. The version moves up by one, a move to canceled frees the attempt
    (``valid_attempt_key`` NULL), a move into a final status stamps ``completed_at`` unless given. True when
    exactly this call changed it; False means the decision changed first (or the move is not allowed) - read it again.
    Without ``to_status`` the fields change on a decision that still holds its gate; ``ANNOTATIONS`` alone may
    change on a decision in any status."""
    unknown = set(changes) - _DECISION_UPDATABLE
    if unknown:
        raise ValueError(f"not an updatable gate decision column: {sorted(unknown)}")
    if "settings_json" in changes:
        changes["settings_json"] = _json(changes["settings_json"])
    if "recovery_reset_required" in changes:
        changes["recovery_reset_required"] = 1 if changes["recovery_reset_required"] else 0
    now = utc_now_ms()
    values: dict = dict(changes)
    if to_status is not None:
        if to_status not in STATUSES:
            raise ValueError(f"unknown gate decision status {to_status!r}")
        sources = tuple(s for s, targets in TRANSITIONS.items() if to_status in targets)
        values["status"] = to_status
        if to_status == CANCELED:
            values["valid_attempt_key"] = None
        if to_status in (SUCCEEDED, ABANDONED, CANCELED) and "completed_at" not in changes:
            values["completed_at"] = now
        # No status leads to this one: NULL matches no row.
        in_status = [_dec.status.in_(sources) if sources else sa.null()]
    elif set(changes) <= ANNOTATIONS:
        in_status = []
    else:
        in_status = [_dec.status.in_(RESERVING)]
    values["decision_version"] = _dec.decision_version + 1
    values["updated_at"] = now
    affected = get_store()._execute_affected(
        sa.update(tables.gate_decisions)
        .where(_dec.decision_id == decision_id, _dec.decision_version == int(expected_version), *in_status)
        .values(values))
    return affected == 1


# ── effects ──────────────────────────────────────────────────────────────────

def effects_of(decision_id: str) -> list[dict]:
    """The evidence rows of a decision, in the order the phases were first recorded."""
    if not available():
        return []
    return [_decoded(r, "evidence_json") for r in _all(
        sa.select(tables.gate_decision_effects).where(_eff.decision_id == decision_id)
        .order_by(_eff.created_at, _eff.phase))]


def effect(decision_id: str, phase: str) -> Optional[dict]:
    if not available():
        return None
    return _decoded(_one(
        sa.select(tables.gate_decision_effects).where(_eff.decision_id == decision_id, _eff.phase == phase)),
        "evidence_json")


def record_effect(decision_id: str, phase: str, *, new_attempt: bool = False, **fields: Any) -> dict:
    """Store what a phase did, in the phase's one row: created at the first call, then updated in place (a retry runs
    the phase again and never adds a second row). Every call moves the evidence version; ``new_attempt`` also counts
    one more run of the phase. ``evidence`` (a dict) is stored as ``evidence_json``. Returns the row."""
    if "evidence" in fields:
        fields["evidence_json"] = _json(fields.pop("evidence"))
    unknown = set(fields) - set(_EFFECT_UPDATABLE)
    if unknown:
        raise ValueError(f"not an updatable effect column: {sorted(unknown)}")
    now = utc_now_ms()
    store = get_store()
    if effect(decision_id, phase) is None:
        store._execute(sa.insert(tables.gate_decision_effects).values(
            {"status": PENDING, **fields, "decision_id": decision_id, "phase": phase, "attempt_count": 1,
             "evidence_version": 1, "created_at": now, "updated_at": now}))
    else:
        values = {**fields, "evidence_version": _eff.evidence_version + 1, "updated_at": now}
        if new_attempt:
            values["attempt_count"] = _eff.attempt_count + 1
        store._execute(sa.update(tables.gate_decision_effects)
                       .where(_eff.decision_id == decision_id, _eff.phase == phase).values(values))
    return effect(decision_id, phase)


# ── archive checkpoints ──────────────────────────────────────────────────────

def insert_checkpoint(row: dict) -> dict:
    """Store one archive checkpoint. The archive id, the decision id and the ref are each unique: a second
    checkpoint of a group is a new row, and the same decision or ref twice is refused (the store raises)."""
    data = dict(row)
    data.setdefault("archive_id", new_archive_id())
    data.setdefault("preserved_at", utc_now_ms())
    data["restore_info"] = _json(data.get("restore_info"))
    get_store()._execute(sa.insert(tables.gate_archive_checkpoints).values(
        {c: data[c] for c in _CHECKPOINT_COLUMNS if c in data}))
    return checkpoint(data["archive_id"])


def checkpoint(archive_id: str) -> Optional[dict]:
    if not available():
        return None
    return _decoded(_one(sa.select(tables.gate_archive_checkpoints).where(_chk.archive_id == archive_id)),
                    "restore_info")


def checkpoint_of_decision(decision_id: str) -> Optional[dict]:
    if not available():
        return None
    return _decoded(_one(sa.select(tables.gate_archive_checkpoints).where(_chk.decision_id == decision_id)),
                    "restore_info")


def checkpoints_of_group(group_id: str) -> list[dict]:
    """Every checkpoint of a group, oldest first - none is replaced by a later one."""
    if not available():
        return []
    return [_decoded(r, "restore_info") for r in _all(
        sa.select(tables.gate_archive_checkpoints).where(_chk.group_id == group_id)
        .order_by(_chk.preserved_at, _chk.archive_id))]


def checkpoints_of_project(project_id: str) -> list[dict]:
    """every gate checkpoint of the project's groups, newest first - one row per round, the
    rows the existing archive list shows beside the v0.1 group archives."""
    if not available():
        return []
    return [_decoded(r, "restore_info") for r in _all(
        sa.select(tables.gate_archive_checkpoints)
        .where(_chk.group_id.in_(sa.select(_grp.group_id).where(_grp.project_id == project_id)))
        .order_by(_chk.preserved_at.desc(), _chk.archive_id.desc()))]


def mark_restored(archive_id: str) -> bool:
    """A gate checkpoint restore does not consume the checkpoint: it only notes when."""
    return get_store()._execute_affected(
        sa.update(tables.gate_archive_checkpoints).where(_chk.archive_id == archive_id)
        .values(last_restored_at=utc_now_ms())) == 1


# ── cleanup records ──────────────────────────────────────────────────────────

def insert_cleanup(row: dict) -> dict:
    """Store one cleanup outcome with the HEAD it was judged at and the basis it relied on."""
    data = dict(row)
    data.setdefault("cleanup_id", new_cleanup_id())
    data.setdefault("created_at", utc_now_ms())
    data["evidence_json"] = _json(data.pop("evidence", data.get("evidence_json")))
    for flag in ("reachable", "keep_requested"):
        if data.get(flag) is not None:
            data[flag] = 1 if data[flag] else 0
    data.setdefault("keep_requested", 0)
    get_store()._execute(sa.insert(tables.gate_cleanup_records).values(
        {c: data[c] for c in _CLEANUP_COLUMNS if c in data}))
    return cleanup(data["cleanup_id"])


def cleanup(cleanup_id: str) -> Optional[dict]:
    if not available():
        return None
    return _decoded(_one(sa.select(tables.gate_cleanup_records).where(_cln.cleanup_id == cleanup_id)),
                    "evidence_json")


def cleanups_of_group(group_id: str) -> list[dict]:
    """A group's cleanup records, oldest first; the last one carries the real end HEAD a slot restore starts from."""
    if not available():
        return []
    return [_decoded(r, "evidence_json") for r in _all(
        sa.select(tables.gate_cleanup_records).where(_cln.group_id == group_id)
        .order_by(_cln.created_at, _cln.cleanup_id))]


def cleanup_of_job(job_id: str) -> Optional[dict]:
    """the record a ``gate_cleanup`` job wrote (one per job; a resumed job writes it once)."""
    if not available():
        return None
    # A missing value matches no row; ``== None`` would match the records without a job.
    of_job = sa.null() if job_id is None else _cln.job_id == job_id
    return _decoded(_one(
        sa.select(tables.gate_cleanup_records).where(of_job).order_by(_cln.created_at, _cln.cleanup_id)),
        "evidence_json")


# ── what the effects say, and the recovery requests ────

# The phases whose effect is outside the Flow's own records: a target branch merge, a remote push, an
# archive ref. The snapshot pin is the job's own internal ref and is no external effect. the earlier implementation (NR): the push
# phase's remote sync (``remote_sync``: a merge of the remote tip into the target, its own row) is one too.
EXTERNAL_PHASES = ("merge", "remote_sync", "push", "archive")
EFFECTS_NONE, EFFECTS_PRESENT, EFFECTS_UNKNOWN = "none", "present", "unknown"


def _changed(row: dict) -> bool:
    evidence = row.get("evidence") or {}
    return evidence.get("changed", True) is not False


def _sync_rounds_landed(row: dict) -> bool:
    """a ``remote_sync`` row keeps every done round in ``evidence.rounds``; a later round that is
    pending (conflict), failed (aborted, interrupted, refused) or rewritten never takes back an earlier round's sync
    commit - the local target moved to it."""
    if row.get("phase") != "remote_sync":
        return False
    rounds = (row.get("evidence") or {}).get("rounds") or []
    return any(isinstance(r, dict) and r.get("sync_commit") for r in rounds)


def effects_state(decision_id: str) -> str:
    """``unknown`` when a phase's outcome outside is not known (in flight, timed out, unprovable), else ``present``
    when a phase changed something outside (a merge commit, a pushed ref, an archive ref, a sync commit of any done
    remote sync round), else ``none`` - the evidence a cancel with no effect needs. A phase that found
    its result already there changed nothing. The decision's effects are cumulative: the ``remote_sync`` row's current
    round and every round it recorded done are both judged (``_sync_rounds_landed``)."""
    state = EFFECTS_NONE
    for row in effects_of(decision_id):
        if row["phase"] not in EXTERNAL_PHASES:
            continue
        if row["status"] == UNKNOWN:
            return EFFECTS_UNKNOWN
        if (row["status"] == DONE and _changed(row)) or _sync_rounds_landed(row):
            state = EFFECTS_PRESENT
    return state


def evidence_version(decision_id: str) -> int:
    """One number for the whole evidence of a decision: it moves whenever any phase's evidence moves (each row's
    version only grows), so a closer can say which evidence it reviewed (resolve)."""
    return sum(int(r.get("evidence_version") or 0) for r in effects_of(decision_id))


def evidence_refs(decision_id: str) -> list[str]:
    """(resolve: the evidence version and references the person reviewed): one reference per
    phase evidence row, ``<decision id>/<phase>@<that row's evidence version>``, in phase order. A reference names
    exactly one state of one row of this decision, so a moved row or another decision's row is told apart."""
    return sorted(f"{decision_id}/{r['phase']}@{int(r.get('evidence_version') or 0)}"
                  for r in effects_of(decision_id))


# what an abandon could not keep under a recovery ref stays an obligation in the phase's
# evidence (``retention``: the SHA, the ref it should have, kept or not). Nothing may delete what holds such a SHA:
# the end cleanup keeps the slot until the ref is written (it tries again itself, under M).
RETENTION_KEY = "retention"


def retention_obligations(group_id: str) -> list[dict]:
    """The group's unkept recovery obligations: ``[{decision_id, phase, sha, ref}]``."""
    out = []
    for row in decisions_of_group(group_id):
        for eff in effects_of(row["decision_id"]):
            keep = (eff.get("evidence") or {}).get(RETENTION_KEY) or {}
            if keep.get("sha") and not keep.get("kept"):
                out.append({"decision_id": row["decision_id"], "phase": eff["phase"], "sha": keep["sha"],
                            "ref": keep.get("ref")})
    return out


REQUEST_TABLE = "gate_decision_requests"
RETRY, CANCEL, RESOLVE = "retry", "cancel", "resolve"
RECOVERY_ACTIONS = (RETRY, CANCEL, RESOLVE)


def recovery_request(decision_id: str, actor_user_id: str, action: str, request_id: str) -> Optional[dict]:
    """The stored retry / cancel / resolve request of this key (migration 160), or None."""
    if not get_store().table_exists(REQUEST_TABLE):
        return None
    return _decoded(_one(
        sa.select(tables.gate_decision_requests)
        .where(_req.decision_id == decision_id, _req.actor_user_id == actor_user_id, _req.action == action,
               _req.request_id == request_id)),
        "response_json")


def insert_recovery_request(decision_id: str, actor_user_id: str, action: str, request_id: str, fingerprint: str,
                            http_status: int, response: dict) -> None:
    """Store one accepted request inside the transaction that did what it asked (a refusal stores nothing)."""
    if action not in RECOVERY_ACTIONS:
        raise ValueError(f"not a recovery action: {action!r}")
    get_store()._execute(sa.insert(tables.gate_decision_requests).values(
        decision_id=decision_id, actor_user_id=actor_user_id, action=action, request_id=request_id,
        request_fingerprint=fingerprint, http_status=int(http_status), response_json=_json(response),
        created_at=utc_now_ms()))

