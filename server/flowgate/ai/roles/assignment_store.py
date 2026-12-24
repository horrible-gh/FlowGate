"""Stage assignments.

Migration 164: ``graph_stage_assignments`` (one row per ``(attempt_id, stage, seq)``) and
the ``assignment_stage`` / ``assignment_seq`` columns of the execution ledger ``graph_attempt_runs``.

- First writer wins: read, else insert under a savepoint; a loser gets the winner's row and writes no
  ledger request. Writes run inside the caller's Flow guard, which already serializes a Flow's assignments, so the
  savepoint is the line of defence for a write that skipped the guard.
- After the INSERT only ``stage_state``, ``fail_cause``, ``verdict``, ``intent_kind`` and ``intent_exec_id`` change,
  through exactly two UPDATE statements (state CAS and one-time intent). A test pins that list.
- An invalidated attempt keeps its rows; they go only with the attempt row itself (run / Flow delete: FK cascade,
  and on SQLite the trigger of migration 164).
- ``seq`` is 0 for the instruction and result stages and 1, 2, … per submission for the review stages.
  ``is_legacy_attempt`` = ``not available() or not has_any(attempt_id)``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.infra.db.dialect import MYSQL

TABLE = "graph_stage_assignments"
LEDGER_TABLE = "graph_attempt_runs"

_a = tables.graph_stage_assignments.c
_e = tables.graph_attempt_runs.c

INSTRUCTION, RESULT, RESULT_REVIEW, INSTRUCTION_REVIEW = "instruction", "result", "result_review", "instruction_review"
STAGES = (INSTRUCTION, RESULT, RESULT_REVIEW, INSTRUCTION_REVIEW)
REVIEW_STAGES = (RESULT_REVIEW, INSTRUCTION_REVIEW)
ACTORS = ("ai", "person", "no_review", "wait_setup", "wait_unavailable")
STAGE_STATES = ("active", "waiting", "done", "failed")
INTENT_EXECUTION, INTENT_APPROVAL = "execution", "approval"

# Fixed at the INSERT …
IMMUTABLE_COLUMNS = (
    "attempt_id", "stage", "seq", "run_id", "group_id", "node_key", "role", "actor", "actor_reason",
    "provider_id", "provider_name", "role_value_kind", "role_value_provider_id", "source", "cause",
    "plan_instruction_type", "plan_result_type", "reused_doc_id", "review_rounds", "rework_provider_id",
    "author", "author_provider_id", "basis_doc_id", "basis_revision_no", "basis_rejection_count", "decided_at",
)
# The only columns state and intent updates set (with updated_at).
MUTABLE_COLUMNS = ("stage_state", "fail_cause", "verdict", "intent_kind", "intent_exec_id")
COLUMNS = (*IMMUTABLE_COLUMNS, *MUTABLE_COLUMNS, "updated_at")

_INSERT = (
    "INSERT INTO graph_stage_assignments (" + ", ".join(COLUMNS) + ") VALUES ("
    + ", ".join("?" for _ in COLUMNS) + ")"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 164 is applied: every attempt is a pre-feature attempt."""
    return get_store().table_exists(TABLE)


def read(attempt_id: str, stage: str, seq: int = 0) -> Optional[dict]:
    """Read a specific assignment (the result uses stage 'result' and seq 0). Read errors propagate."""
    return get_store()._fetch_one(
        sa.select(tables.graph_stage_assignments)
        .where(_a.attempt_id == attempt_id, _a.stage == stage, _a.seq == seq))


def _read_committed(attempt_id: str, stage: str, seq: int) -> Optional[dict]:
    """The winner's row after a lost insert. MySQL REPEATABLE READ would replay the first snapshot, so it
    takes a locking (current) read; PostgreSQL READ COMMITTED and SQLite see the committed row plainly."""
    store = get_store()
    sql = "SELECT * FROM graph_stage_assignments WHERE attempt_id = ? AND stage = ? AND seq = ?"
    if store.dialect == MYSQL:
        sql += " FOR UPDATE"
    return store._fetch_one(sql, [attempt_id, stage, seq])


def latest(attempt_id: str, stage: str) -> Optional[dict]:
    """The stage's assignment with the largest ``seq`` (``current_review_assignment``). None = none."""
    return get_store()._fetch_one(
        sa.select(tables.graph_stage_assignments).where(_a.attempt_id == attempt_id, _a.stage == stage)
        .order_by(_a.seq.desc()).limit(1))


def has_any(attempt_id: str) -> bool:
    """The attempt has at least one assignment (False = pre-feature attempt)."""
    return get_store()._fetch_one(
        sa.select(_a.attempt_id).where(_a.attempt_id == attempt_id).limit(1)) is not None


def for_node(run_id: str, node_key: str, attempt_id: str) -> list[dict]:
    """The node's assignments in one attempt (run read: wait reason, reconcile)."""
    return list(get_store()._fetch_all(
        sa.select(tables.graph_stage_assignments)
        .where(_a.run_id == run_id, _a.node_key == node_key, _a.attempt_id == attempt_id)
        .order_by(_a.stage, _a.seq)) or [])


def asked_for_revision(stage: str, doc_id: str, revision_no: int) -> bool:
    """some assignment of ``stage`` (any attempt, any ``seq``) was already asked with the basis
    ``(doc_id, revision_no)`` — whatever its ``basis_rejection_count``: a revision rejected and put back in review
    (``rejected`` + submit -> ``revised``) keeps its number and is still the same revision."""
    return get_store()._fetch_one(
        sa.select(_a.attempt_id)
        .where(_a.stage == stage, _a.basis_doc_id == doc_id, _a.basis_revision_no == int(revision_no))
        .limit(1)) is not None


def ledger_columns_available() -> bool:
    """The ledger's assignment columns exist (migration 164). Before it, the ledger stores no assignment binding and the lookup returns none."""
    store = get_store()
    return store.column_exists(LEDGER_TABLE, "assignment_stage") and store.column_exists(LEDGER_TABLE, "assignment_seq")


def ledger_exec_for(attempt_id: str, stage: str, seq: int) -> Optional[str]:
    """The newest ledger request made for this assignment. None = none."""
    if not ledger_columns_available():
        return None
    row = get_store()._fetch_one(
        sa.select(_e.exec_id)
        .where(_e.attempt_id == attempt_id, _e.assignment_stage == stage, _e.assignment_seq == seq)
        .order_by(_e.created_at.desc()).limit(1))
    return row["exec_id"] if row else None


def insert_if_absent(row: Mapping) -> tuple[dict, bool]:
    """Record the assignment unless its key already has one. Returns ``(stored row, inserted)``; a
    loser (``inserted`` False) gets the row that won and must not write a ledger request.

    Inside the caller's Flow guard transaction (the savepoint needs it). ``row`` holds the columns by name;
    ``updated_at`` defaults to ``decided_at``. A CHECK violation is an error, never "already there".
    """
    unknown = set(row) - set(COLUMNS)
    if unknown:
        raise ValueError(f"not a stage assignment column: {sorted(unknown)}")
    key = (row["attempt_id"], row["stage"], row["seq"])
    found = read(*key)                                                     # ①
    if found is not None:
        return found, False
    values = {column: row.get(column) for column in COLUMNS}
    if values["updated_at"] is None:
        values["updated_at"] = values["decided_at"]
    if get_store().insert_isolated(_INSERT, [values[column] for column in COLUMNS], "fg_gsa_ins"):   # ②
        return read(*key) or values, True
    winner = _read_committed(*key)                                          # ④
    if winner is None:
        raise RuntimeError("stage assignment conflict without a committed row")
    return winner, False


def update_state(attempt_id: str, stage: str, seq: int, expected_state: str, stage_state: str,
                 fail_cause: Optional[str] = None, verdict: Optional[str] = None, now: Optional[str] = None) -> bool:
    """Move ``stage_state`` (with ``fail_cause`` / ``verdict``) only from ``expected_state`` (CAS). True when
    the row moved. The stage transition policy determines permitted moves; ``done`` / ``failed`` have no way out."""
    return get_store()._execute_affected(
        sa.update(tables.graph_stage_assignments)
        .where(_a.attempt_id == attempt_id, _a.stage == stage, _a.seq == seq, _a.stage_state == expected_state)
        .values(stage_state=stage_state, fail_cause=fail_cause, verdict=verdict, updated_at=now or _now())) == 1


def set_intent(attempt_id: str, stage: str, seq: int, intent_kind: str, intent_exec_id: Optional[str] = None,
               now: Optional[str] = None) -> bool:
    """Fill the execution intent once (``execution`` + ledger ``exec_id``, or ``approval``). False = it was
    already filled; read it back with ``read``."""
    return get_store()._execute_affected(
        sa.update(tables.graph_stage_assignments)
        .where(_a.attempt_id == attempt_id, _a.stage == stage, _a.seq == seq, _a.intent_kind.is_(None))
        .values(intent_kind=intent_kind, intent_exec_id=intent_exec_id, updated_at=now or _now())) == 1
