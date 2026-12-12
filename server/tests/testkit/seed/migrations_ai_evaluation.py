"""Rows for the AI evaluation run and AI group constraint checks."""
from __future__ import annotations

from testkit.seed import migrations_probe as probe
from testkit.seed.migrations_ai_providers import add_provider

STAMP = "2026-01-01T00:00:00Z"
FINGERPRINT = "a" * 64
DEDUPE_KEY = "b" * 64
NAME_HASH = "c" * 64


def evaluation_row(project_id: str, evaluation_id: str, seq: int, **over) -> dict:
    row = {"evaluation_id": evaluation_id, "project_id": project_id, "project_run_seq": seq, "provider_id": "provider",
           "subject_fingerprint": FINGERPRINT, "lifecycle": "pending", "created_at": STAMP, "updated_at": STAMP}
    row.update(over)
    return row


def add_pause_parents(scratch, suffix: str) -> dict:
    """The parent rows a paused chain and a finished run need; returns the ids the rows then point at."""
    ids = {"project": f"p_{suffix}", "group": f"g_{suffix}", "doc": f"d_{suffix}", "user": f"u_{suffix}",
           "ai_group": f"ag_{suffix}", "reworker": f"rw_{suffix}"}
    scratch.add_project(ids["project"])
    scratch.add_group(ids["project"], ids["group"], "OPEN")
    scratch.add_document(ids["project"], ids["doc"], "draft")
    scratch.add_user(ids["user"])
    add_provider(scratch, ids["reworker"], f"Name of {ids['reworker']}")
    probe.insert_row(scratch, "ai_groups", group_row(ids["ai_group"], name_key_hash=(suffix + "0" * 64)[:64]))
    return ids


def paused_chain_row(ids: dict, **over) -> dict:
    row = {"group_id": ids["group"], "doc_ref": ids["doc"], "paused_by": ids["user"], "paused_at": STAMP,
           "created_at": STAMP, "updated_at": STAMP}
    row.update(over)
    return row


def invoke_run_row(ids: dict, run_id: str, **over) -> dict:
    row = {"run_id": run_id, "group_id": ids["group"], "project_id": ids["project"], "doc_ref": ids["doc"],
           "mode": "single", "started_at": STAMP, "finished_at": STAMP, "created_at": STAMP, "updated_at": STAMP}
    row.update(over)
    return row


def stored_columns(scratch, table: str, key_column: str, key: str, columns) -> dict:
    """The given columns of the one row of ``table`` whose ``key_column`` is ``key``."""
    found = scratch.query(f"SELECT {', '.join(columns)} FROM {table} WHERE {key_column} = ?", [key])
    return found[0] if found else {}


def group_row(group_id: str, **over) -> dict:
    row = {"ai_group_id": group_id, "name": group_id, "name_key": group_id, "name_key_hash": NAME_HASH,
           "created_at": STAMP, "updated_at": STAMP}
    row.update(over)
    return row
