"""Rows and parent rows for the AI role tables (migrations 163, 164 and 165).

``user_ai_role_defaults``, ``graph_node_role_slots``, ``graph_node_role_init``, ``graph_stage_assignments`` and
``ai_role_invocations`` carry NULL-safe CHECK rules. The builders return a valid row and let a test override the
columns it wants to break; ``refuses`` reports whether the database refused the result.
"""
from __future__ import annotations

import itertools

from testkit.seed import migrations_probe as probe
from testkit.seed.migrations import Scratch

T = "2026-10-30T00:00:00.000+00:00"
HEX = "0123456789abcdef" * 4

KEYS = {
    "user_ai_role_defaults": ("user_id",),
    "graph_node_role_slots": ("group_id", "node_key", "role"),
    "graph_node_role_init": ("group_id", "node_key"),
    "graph_stage_assignments": ("attempt_id", "stage", "seq"),
    "ai_role_invocations": ("inv_id",),
}
NEW_INDEXES = {"idx_gsa_run_node", "idx_gsa_intent", "idx_graph_exec_assignment", "ux_ari_inv", "ux_ari_run_launch",
               "idx_ari_unit", "idx_ari_exec", "idx_ari_target_node", "idx_air_graph_exec"}
ADDED_COLUMNS = {"graph_attempt_runs": {"assignment_stage", "assignment_seq"},
                 "ai_invoke_runs": {"invocation_origin_kind", "graph_exec_id"}}
TRIGGERS = {"trg_graph_node_role_slots_group_deleted", "trg_graph_node_role_init_group_deleted",
            "trg_graph_stage_assignments_attempt_deleted"}


# ── parents ──────────────────────────────────────────────────────────────────

def seed_project(scratch: Scratch) -> None:
    scratch.add_project("p1")


def add_parents(scratch: Scratch, group: str, run: str, attempt: str, user: str) -> None:
    """A user, a Flow with a confirmed revision, a running run and an active attempt of node ``n1``."""
    scratch.add_user(user)
    scratch.add_group("p1", group, "OPEN")
    scratch.execute("INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, confirmed_at) "
                    "VALUES (?, 1, 1, ?)", [group, T])
    scratch.execute("INSERT INTO graph_runs (run_id, group_id, revision_no, status, started_at, policy_source, "
                    "policy_set_id, policy_set_version, policy_digest, updated_at) "
                    "VALUES (?, ?, 1, 'running', ?, 'flow', 'ps', '1', ?, ?)", [run, group, T, HEX, T])
    scratch.execute("INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, created_at) "
                    "VALUES (?, ?, 'n1', 1, 'active', ?)", [attempt, run, T])


def refuses(scratch: Scratch, table: str, row: dict) -> bool:
    return probe.is_refused(scratch, table, row, KEYS[table])


def case_id(*parts) -> str:
    """A readable test id from ``(kind, overrides, refused)`` or ``(overrides, refused)``."""
    *head, refused = parts
    overrides = head[-1]
    label = ",".join(f"{key}={value!r}" for key, value in overrides.items()) or "defaults"
    prefix = f"{head[0]}:" if len(head) > 1 else ""
    return f"{prefix}{label}->{'refused' if refused else 'kept'}"


# ── row builders ─────────────────────────────────────────────────────────────

def account_row(**over) -> dict:
    row = {"user_id": "u1", "instruction_kind": "not_used", "execution_kind": "not_used", "review_kind": "not_used",
           "setup_completed_at": T, "updated_at": T}
    row.update(over)
    return row


def slot_row(**over) -> dict:
    row = {"group_id": "g1", "node_key": "n1", "role": "execution", "set_at": T}
    row.update(over)
    return row


def init_row(**over) -> dict:
    row = {"group_id": "g1", "node_key": "n1", "created_at": T}
    row.update(over)
    return row


def assignment(**over) -> dict:
    row = {"attempt_id": "a1", "stage": "instruction", "seq": 0, "run_id": "r1", "group_id": "g1", "node_key": "n1",
           "role": "instruction", "actor": "ai", "provider_id": "p", "source": "card_slot", "decided_at": T,
           "stage_state": "active", "updated_at": T}
    row.update(over)
    return row


def review(**over) -> dict:
    row = assignment(stage="result_review", seq=1, role="review", review_rounds=1, author="ai", basis_doc_id="d",
                     basis_revision_no=1, basis_rejection_count=0)
    row.update(over)
    return row


STAGE_BUILDERS = {"a": assignment, "r": review}

_invocation_numbers = itertools.count(1)


def invocation(**over) -> dict:
    n = next(_invocation_numbers)
    row = {"inv_id": f"run{n}#1", "create_seq": n, "ai_run_id": f"run{n}", "launch_no": 1, "origin_kind": "non_card",
           "requested_model_state": "value", "requested_model_value": "m", "result": "running", "link_kind": "first",
           "unit_kind": "run", "unit_key_hash": HEX, "created_at": T, "updated_at": T}
    row.update(over)
    return row


def ended(**over) -> dict:
    row = invocation(result="succeeded", ended_at=T, confirmed_model_state="unverifiable",
                     unverifiable_reason="no_result")
    row.update(over)
    return row


INVOCATION_BUILDERS = {"i": invocation, "e": ended}


# ── a Flow with every kind of row, and the deletes that must take some of them ───────────────────

def add_family(scratch: Scratch, tag: str) -> dict:
    """Parents named after ``tag`` plus one row of each role table; returns the ids."""
    ids = {"group": f"g_{tag}", "run": f"r_{tag}", "attempt": f"a_{tag}", "user": f"u_{tag}"}
    add_parents(scratch, **ids)
    probe.insert_row(scratch, "user_ai_role_defaults", account_row(
        user_id=ids["user"], instruction_kind="assigned", instruction_provider_id="gone",
        instruction_provider_name="Gone AI"))
    probe.insert_row(scratch, "graph_node_role_slots", slot_row(
        group_id=ids["group"], kind="assigned", provider_id="gone", source="card_explicit", set_by=ids["user"]))
    probe.insert_row(scratch, "graph_node_role_init", init_row(group_id=ids["group"], state="pending_init"))
    probe.insert_row(scratch, "graph_stage_assignments", assignment(
        attempt_id=ids["attempt"], run_id=ids["run"], group_id=ids["group"]))
    probe.insert_row(scratch, "ai_role_invocations", invocation(
        inv_id=f"keep_{tag}#1", ai_run_id=f"keep_{tag}", target_group_id=None))
    return ids


def invalidate_attempt(scratch: Scratch, attempt: str) -> None:
    scratch.execute("UPDATE graph_node_attempts SET status = 'invalidated' WHERE attempt_id = ?", [attempt])


def delete_attempt(scratch: Scratch, attempt: str) -> None:
    scratch.execute("DELETE FROM graph_node_attempts WHERE attempt_id = ?", [attempt])


def delete_group(scratch: Scratch, group: str) -> None:
    scratch.execute("DELETE FROM groups WHERE group_id = ?", [group])


def delete_user(scratch: Scratch, user: str) -> None:
    scratch.execute("DELETE FROM users WHERE user_id = ?", [user])


def set_foreign_keys(scratch: Scratch, enabled: bool) -> None:
    """SQLite only: foreign key enforcement of this scratch database's connection."""
    scratch.execute(f"PRAGMA foreign_keys = {'ON' if enabled else 'OFF'}")
