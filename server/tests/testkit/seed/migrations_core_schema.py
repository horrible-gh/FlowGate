"""Rows for the core schema checks: views, token scopes, conversation tables and the group archive columns."""
from __future__ import annotations

from testkit.seed import migrations_probe as probe
from testkit.seed.migrations import Scratch
from testkit.seed.migrations_ai_providers import add_provider

STAMP = "2026-01-01T00:00:00Z"
HASH = "d" * 64

TOKEN_COLUMNS = {"scratch_dir", "continuation_instruction_mode", "provider_id", "ai_run_id",
                 "continuation_auto_approve_item_seqs", "revoke_claim"}
CONVERSATION_TABLES = {"conversation_turns", "conversation_participants", "conversation_docs"}
CONVERSATION_INDEXES = {"ux_conversation_turns_doc_seq", "ux_conversation_turns_idem"}

# What a token holds before migration 075a rebuilds the table, and what the upgrade must keep of it.
OLD_TOKEN_KEPT = {"dry_run_count": 3, "merge_id": 7}
CHAT_SCOPE_ADDED = ("continuation_instruction_mode", "provider_id", "ai_run_id")
ARCHIVE_COLUMNS = ("archived_at", "archived_by", "archive_restored_at")


def view_names(scratch: Scratch) -> set[str]:
    if scratch.kind == "sqlite":
        sql = "SELECT name FROM sqlite_master WHERE type = 'view'"
    elif scratch.kind == "postgres":
        sql = "SELECT table_name AS name FROM information_schema.views WHERE table_schema = current_schema()"
    else:
        sql = "SELECT table_name AS name FROM information_schema.views WHERE table_schema = DATABASE()"
    return {row["name"].lower() for row in scratch.query(sql)}


def trigger_names(scratch: Scratch) -> set[str]:
    return {row["name"] for row in scratch.query("SELECT name FROM sqlite_master WHERE type = 'trigger'")}


def add_tv_document(scratch: Scratch, project_id: str, doc_id: str) -> None:
    """A test-verification document, the only kind the progress view lists."""
    scratch.execute(
        "INSERT INTO documents (doc_id, project_id, module, type_code, seq, title, status, tv_type, created_at, "
        "updated_at) VALUES (?, ?, 'none', 'TS', 1, 'View probe', 'open', 'TV', ?, ?)",
        [doc_id, project_id, STAMP, STAMP])


def token_row(token_id: str, project_id: str, user_id: str, action_scope: str, **over) -> dict:
    row = {"token_id": token_id, "hash": f"hash-{token_id}", "pepper_id": "v1", "project": project_id,
           "action_scope": action_scope, "issued_to": user_id, "created_at": STAMP, "expires_at": STAMP}
    row.update(over)
    return row


def add_token(scratch: Scratch, token_id: str, project_id: str, user_id: str, action_scope: str, **over) -> None:
    probe.insert_row(scratch, "tokens", token_row(token_id, project_id, user_id, action_scope, **over))


def seed_token_before_chat_scope(scratch: Scratch) -> None:
    """A project, a user and a token holding values in two columns the rebuild has to carry over."""
    scratch.add_project("p_chat")
    scratch.add_user("u_chat")
    add_token(scratch, "tok_keep", "p_chat", "u_chat", "edit", **OLD_TOKEN_KEPT)


def token_snapshot(scratch: Scratch) -> dict:
    """Every column of the seeded token, keyed by lower-case column name."""
    rows = scratch.query("SELECT * FROM tokens WHERE token_id = ?", ["tok_keep"])
    return {name.lower(): value for name, value in rows[0].items()} if rows else {}


def participant_row(doc_id: str, participant_key: str, *, read: int, viewed: int) -> dict:
    return {"doc_id": doc_id, "participant_key": participant_key, "kind": "user", "last_read_seq": read,
            "last_viewed_seq": viewed, "last_seen_at": STAMP}


def add_turn(scratch: Scratch, doc_id: str) -> None:
    probe.insert_row(scratch, "conversation_turns", {
        "doc_id": doc_id, "seq": 1, "speaker": "user", "participant_key": "user:u", "body": "hello",
        "body_hash": HASH, "idempotency_key": "turn-key-000001", "idempotency_hash": HASH, "created_at": STAMP})


def delete_document(scratch: Scratch, doc_id: str) -> None:
    scratch.execute("DELETE FROM documents WHERE doc_id = ?", [doc_id])


def delete_provider(scratch: Scratch, provider_id: str) -> None:
    scratch.execute("DELETE FROM ai_providers WHERE provider_id = ?", [provider_id])


def token_provider(scratch: Scratch, token_id: str) -> list:
    return scratch.query("SELECT provider_id FROM tokens WHERE token_id = ?", [token_id])


def add_token_with_provider(scratch: Scratch, token_id: str, project_id: str, user_id: str, provider_id: str) -> None:
    add_provider(scratch, provider_id, f"Name of {provider_id}")
    add_token(scratch, token_id, project_id, user_id, "chat", provider_id=provider_id)


FLOW_PROJECT = "p_archive"
FLOW_IDS = ("g_target", "g_untouched")


def seed_flows(scratch: Scratch) -> None:
    scratch.add_project(FLOW_PROJECT)
    for group_id in FLOW_IDS:
        scratch.add_group(FLOW_PROJECT, group_id, "OPEN")


def flow_rows(scratch: Scratch) -> list[dict]:
    return scratch.query("SELECT group_id, title, status, updated_at FROM groups WHERE project_id = ? "
                         "ORDER BY group_id", [FLOW_PROJECT])


def flow_archive_rows(scratch: Scratch) -> list[tuple]:
    rows = scratch.query(f"SELECT {', '.join(ARCHIVE_COLUMNS)} FROM groups WHERE project_id = ? ORDER BY group_id",
                         [FLOW_PROJECT])
    return [tuple(row[column] for column in ARCHIVE_COLUMNS) for row in rows]
