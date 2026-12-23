"""Builders the workspace/project tests need beyond the shared seed: numbered Flows, workflow
sequences, searchable conversation turns and the settings lock rows.

Every builder needs the ``store`` fixture (or ``client``, which includes it) to be active.
"""
from __future__ import annotations

import hashlib

TURN_CREATED_AT = "2026-07-29T10:00:00+09:00"


def create_numbered_group(project: dict, group_id: str, *, title: str | None = None) -> dict:
    """A Flow row whose id is the given numeric code (``"0001"``), as the numbering jobs expect."""
    from flowgate.workspace.project.repository import groups

    return groups.create({"group_id": group_id, "project_id": project["project_id"],
                          "title": title or f"Numbered {group_id}"})


def mark_workflow_in_progress(requirement: dict) -> None:
    """Make ``requirement`` (an R document) the active requirement of its Flow."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE documents SET doc_review_status = 'wf_in_progress' WHERE doc_id = ?",
                         [requirement["doc_id"]])


def add_workflow_sequence(requirement: dict, steps: tuple[str, ...] = ("D", "T")) -> int:
    """Give ``requirement`` a workflow sequence of ``steps`` (document type codes, none done yet)."""
    from flowgate.infra.db.connection import get_store, now_iso

    store, doc_id, stamp = get_store(), requirement["doc_id"], now_iso()
    row = store._fetch_one("SELECT id FROM workflow_sequences WHERE doc_id = ?", [doc_id])
    if row is None:
        store._execute("INSERT INTO workflow_sequences (doc_id, created_at, updated_at) VALUES (?, ?, ?)",
                       [doc_id, stamp, stamp])
        row = store._fetch_one("SELECT id FROM workflow_sequences WHERE doc_id = ?", [doc_id])
    else:
        store._execute("DELETE FROM workflow_sequence_items WHERE sequence_id = ?", [row["id"]])
    for order, type_code in enumerate(steps):
        store._execute(
            "INSERT INTO workflow_sequence_items (sequence_id, item_seq, type, label, doc_class, sort_order, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [row["id"], order + 1, type_code, type_code, "R", order, stamp, stamp])
    return row["id"]


def add_searchable_turns(doc_id: str, count: int, *, marker: str, start: int = 100) -> list[int]:
    """``count`` migrated turns containing ``marker`` in the conversation ``doc_id``; returns their seq numbers.

    All turns share one timestamp, so every page of a search has to fall back on the seq tie-breaker.
    """
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.conversation.repository import conversation_turns as turns
    from flowgate.workspace.document.core.lookup import content_search

    turns.ensure_migration_row(doc_id)
    get_store()._execute("UPDATE conversation_docs SET migration_state = 'migrated' WHERE doc_id = ?", [doc_id])
    numbers = list(range(start, start + count))
    for seq in numbers:
        key = f"turn-seed:{doc_id}:{seq}"
        body = f"{marker} number {seq}"
        turns.insert_migrated_turn(
            doc_id=doc_id, seq=seq, speaker="user" if seq % 2 else "ai",
            participant_key="user:u1" if seq % 2 else "provider:test:x",
            display_name=None if seq % 2 else "Claude", locale="ko" if seq % 2 else None,
            body=body, body_hash=hashlib.sha256(body.encode()).hexdigest(), based_on_seq=seq - 1,
            idempotency_key=key, idempotency_hash=hashlib.sha256(key.encode()).hexdigest(),
            created_at=TURN_CREATED_AT)
    content_search.reset_cache()
    return numbers


def drop_settings_lock(lock_id: str) -> None:
    """Delete one row of ``system_settings_lock``, so that a writer needing it cannot take the lock."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("DELETE FROM system_settings_lock WHERE lock_id = ?", [lock_id])


def add_row_of_a_missing_group(group_id: str, constraint: str) -> None:
    """A table with one row naming the absent ``group_id``; its foreign key is only checked when the row changes."""
    from flowgate.infra.db.connection import get_store

    store = get_store()
    store._execute("CREATE TABLE strays (group_id TEXT)")
    store._execute("INSERT INTO strays (group_id) VALUES (?)", [group_id])
    store._execute(f"ALTER TABLE strays ADD CONSTRAINT {constraint} FOREIGN KEY (group_id)"
                   " REFERENCES groups (group_id) NOT VALID")


def set_review_status(document: dict, status: str) -> None:
    """Set the review status the dashboard and the workflow head read (``approved``, ``wf_done``, ...)."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE documents SET doc_review_status = ? WHERE doc_id = ?", [status, document["doc_id"]])


def record_step_result(requirement: dict, step: int, document: dict) -> None:
    """Make ``document`` the result of the ``step``-th (0-based) step of the sequence of ``requirement``."""
    from flowgate.flow.workflow.repository import workflow_sequences as sequences

    sequence = sequences.get_sequence_by_doc_id(requirement["doc_id"])
    item = sequences.get_sequence_items(sequence["id"])[step]
    sequences.set_item_result_doc_id(item["id"], document["doc_id"])


def enable_git(project: dict) -> None:
    """Turn the git integration on for ``project`` (its base checkout is ``<storage>/src/<name>/branches/main``)."""
    from flowgate.delivery.gate.repository import git_integration

    git_integration.upsert_config(project["project_id"],
                                  {"repo_url": "https://git.example.invalid/repo.git", "enabled": True})
