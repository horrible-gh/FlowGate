"""Graph run rows for the project activity reads: a Flow's run in any stored status.

A run reaches ``stopping`` only after the stop's kill wait and a legacy status (``stopped``, ``completed``) only from a
server older than migration 151, so these rows are written directly, the way ``seed.ai_roles.stage_attempt`` writes a
running one. The run holds its Flow (``active_group_id``) as every run the run store reads as the Flow's run does.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)
STAMP = "2026-01-05T09:00:00.000+00:00"


def graph_run(flow: dict, status: str) -> dict:
    """A confirmed revision and a Graph run of ``flow`` stored with ``status``; returns ``{"run_id", "group_id"}``."""
    from flowgate.infra.db.connection import get_store

    run_id, group_id = f"run-activity-{next(_numbers)}", flow["group_id"]
    store = get_store()
    store._execute(
        "INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, confirmed_at) VALUES (?, 1, 1, ?)",
        [group_id, STAMP])
    store._execute(
        "INSERT INTO graph_runs (run_id, group_id, revision_no, status, active_group_id, started_at, last_event_seq, "
        "policy_source, policy_set_id, policy_set_version, policy_digest, updated_at) "
        "VALUES (?, ?, 1, ?, ?, ?, 0, 'system_default', 'policy', '1', ?, ?)",
        [run_id, group_id, status, group_id, STAMP, "0" * 64, STAMP])
    return {"run_id": run_id, "group_id": group_id}
