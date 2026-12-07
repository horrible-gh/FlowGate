"""PostgreSQL-only probes and file sets for the repair files 046a, 107 and the foreign key rebuilds."""
from __future__ import annotations

import shutil
from pathlib import Path

from testkit.seed import migrations as migration_seed

TOKENS_FILE = "107_tokens_failure_origin_review_scope.sql"
REALIGN_FILE = "046a_pg_document_types_sequence_realign.sql"
DOCUMENT_TYPES_STOP = "113_seed_t2_tr2_doctypes.sql"
TOKENS_REBUILD_FILE = "108_tokens_resolve_base_dirty_scope.sql"
CHAT_SOURCE_ACCESS_FILE = "108_user_chat_source_access.sql"
LEGACY_CHECK_NAME = "legacy_tokens_scope_check"
UNRELATED_CHECK_NAME = "tokens_probe_check"
CHECK_VIOLATION = "23514"   # the SQLSTATE PostgreSQL attaches to a refused CHECK
TOKEN_OWNER_PROJECT = "token-probe-project"
TOKEN_OWNER_USER = "token-probe-user"
_STAMP = "2026-01-01T00:00:00Z"


# ── tokens.action_scope CHECK (file 107) ────────────────────────────────────────────────────────

def token_checks(scratch) -> dict[str, str]:
    """``{constraint name: definition}`` of every CHECK on ``tokens``."""
    rows = scratch.query(
        "SELECT c.conname AS name, pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = current_schema() AND t.relname = 'tokens' AND c.contype = 'c'")
    return {row["name"]: row["definition"] for row in rows}


def scope_checks(scratch) -> dict[str, str]:
    """The CHECKs on ``tokens`` that constrain ``action_scope``."""
    return {name: text for name, text in token_checks(scratch).items() if "action_scope" in text}


def drop_scope_checks(scratch) -> None:
    for name in scope_checks(scratch):
        scratch.execute(f'ALTER TABLE tokens DROP CONSTRAINT "{name}"')


def rename_scope_check(scratch, new_name: str) -> None:
    (name,) = scope_checks(scratch)
    scratch.execute(f'ALTER TABLE tokens RENAME CONSTRAINT "{name}" TO "{new_name}"')


def add_unrelated_check(scratch) -> None:
    scratch.execute(f'ALTER TABLE tokens ADD CONSTRAINT "{UNRELATED_CHECK_NAME}" CHECK (length(token_id) > 0)')


def add_token_owner(scratch) -> None:
    """The project and user every probe token belongs to (``tokens`` keys both)."""
    scratch.add_project(TOKEN_OWNER_PROJECT)
    scratch.add_user(TOKEN_OWNER_USER)


def add_token(scratch, token_id: str, scope: str = "edit", *, owner_project: str = TOKEN_OWNER_PROJECT,
              owner_user: str = TOKEN_OWNER_USER) -> None:
    """Store one token row (only the columns every ``tokens`` history has)."""
    scratch.execute(
        "INSERT INTO tokens (token_id, hash, pepper_id, project, action_scope, issued_to, created_at, expires_at) "
        "VALUES (?, ?, 'pepper-probe', ?, ?, ?, ?, ?)",
        [token_id, f"hash-{token_id}", owner_project, scope, owner_user, _STAMP, _STAMP])


def token_refusal(scratch, token_id: str, scope: str):
    """``None`` when a token with this id and scope was stored, else the SQLSTATE of the refusal."""
    try:
        add_token(scratch, token_id, scope)
    except scratch.rejection as error:
        return error.pgcode
    return None


def scope_outcomes(scratch, scopes) -> dict[str, "str | None"]:
    """``{scope: token_refusal}`` for one probe token per scope (every accepted token stays in the table)."""
    return {scope: token_refusal(scratch, f"scope-probe-{number}", scope) for number, scope in enumerate(scopes)}


def token_ids(scratch) -> set[str]:
    return {row["token_id"] for row in scratch.query("SELECT token_id FROM tokens")}


def delete_token(scratch, token_id: str) -> int:
    return scratch.execute("DELETE FROM tokens WHERE token_id = ?", [token_id])


def add_one_shot_claim(scratch, user_id: str, token_id: str) -> None:
    """A ``user_chat_source_access`` row whose one-shot key points at ``token_id`` (``tokens`` -> inbound key)."""
    scratch.execute(
        "INSERT INTO user_chat_source_access (user_id, source_access_mode, one_shot_token_id, one_shot_claimed_at, "
        "created_at, updated_at) VALUES (?, 'edit_once', ?, ?, ?, ?)", [user_id, token_id, _STAMP, _STAMP, _STAMP])


def one_shot_claims(scratch) -> list[tuple[str, str]]:
    rows = scratch.query("SELECT user_id, one_shot_token_id FROM user_chat_source_access ORDER BY user_id")
    return [(row["user_id"], row["one_shot_token_id"]) for row in rows]


# ── document_types sequence (files 046a, 189) ───────────────────────────────────────────────────

def folder_without(workdir: Path, label: str, *, before: str, skip: str) -> Path:
    """The PostgreSQL files that sort before ``before``, leaving out ``skip``."""
    target = Path(workdir) / label
    target.mkdir()
    for path in migration_seed.migration_files("postgres"):
        if path.name < before and path.name != skip:
            shutil.copyfile(path, target / path.name)
    return target


def system_type_codes(scratch) -> set[str]:
    return {row["type_code"] for row in scratch.query("SELECT type_code FROM document_types WHERE project_id IS NULL")}


def type_name_counts(scratch, type_codes) -> dict[str, int]:
    marks = ", ".join("?" for _ in type_codes)
    rows = scratch.query(
        "SELECT t.type_code AS code, COUNT(n.locale) AS names FROM document_types t "
        "JOIN document_type_names n ON n.document_type_id = t.id "
        f"WHERE t.project_id IS NULL AND t.type_code IN ({marks}) GROUP BY t.type_code", list(type_codes))
    return {row["code"]: row["names"] for row in rows}


def add_system_document_type(scratch, type_code: str) -> int:
    """Insert a system type without an id (the sequence hands one out); returns the id it got."""
    scratch.execute(
        "INSERT INTO document_types (project_id, type_code, type_name, series, is_system, is_active, sort_order, "
        "created_at, updated_at) VALUES (NULL, ?, ?, 'general', 1, 1, 99, ?, ?)",
        [type_code, type_code, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"])
    return scratch.query("SELECT id FROM document_types WHERE project_id IS NULL AND type_code = ?",
                         [type_code])[0]["id"]


def max_type_id(scratch) -> int:
    return scratch.query("SELECT MAX(id) AS n FROM document_types")[0]["n"]


# ── foreign keys rebuilt through a backup table ─────────────────────────────────────────────────

def foreign_keys_to(scratch, table: str) -> list[tuple[str, str]]:
    """``(referencing table, constraint text)`` of every foreign key that points at ``table``."""
    rows = scratch.query(
        "SELECT t.relname AS child, pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid WHERE c.contype = 'f' AND c.confrelid = to_regclass(?)::oid "
        "ORDER BY t.relname, c.conname", [table])
    return [(row["child"], row["definition"]) for row in rows]


def inbound_keys(scratch, table: str) -> dict[tuple[str, str], str]:
    """``{(referencing table, constraint name): definition}`` of every foreign key that points at ``table``."""
    rows = scratch.query(
        "SELECT t.relname AS child, c.conname AS name, pg_get_constraintdef(c.oid) AS definition FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid WHERE c.contype = 'f' AND c.confrelid = to_regclass(?)::oid", [table])
    return {(row["child"], row["name"]): row["definition"] for row in rows}


def foreign_key_targets_named(scratch, fragment: str) -> list[str]:
    """Foreign keys whose referenced table name contains ``fragment`` (``child -> target``)."""
    rows = scratch.query(
        "SELECT t.relname AS child, c.confrelid::regclass::text AS target FROM pg_constraint c "
        "JOIN pg_class t ON t.oid = c.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE c.contype = 'f' AND n.nspname = current_schema() ORDER BY t.relname")
    return [f"{row['child']} -> {row['target']}" for row in rows if fragment in row["target"]]
