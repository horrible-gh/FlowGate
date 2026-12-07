"""PostgreSQL foreign keys survive the files that rebuild a table through a backup name.

A rebuild renames ``tokens`` to a ``tokens_before_*`` backup, creates a new ``tokens`` and drops the backup.
A foreign key restored against the backup would point at a table that no longer exists, so each key that
pointed at a rebuilt table must reference the live table once every file has run. PostgreSQL only.

Two kinds of check:

- the schema a new database ends with (no backup table left, no key aimed at one);
- an installation that already holds an inbound key when the rebuild file arrives. A new database
  creates ``user_chat_source_access`` after the ``tokens`` rebuild, so only this second kind runs the
  rebuild's restore code: the file is applied to a database that already has the key and its rows.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_pg_repairs as pg_seed

REBUILT_THROUGH_A_BACKUP = (
    "tokens_before_workflow_decide_scope", "tokens_before_review_scope", "tokens_before_test_run_scope",
    "tokens_before_workflow_sequence_edit_scope", "tokens_before_chat_scope", "tokens_before_base_dirty_scope",
    "ai_invoke_runs_before_unlimited_attempts", "remote_tool_op_log_before_patch_stat",
)
CLAIMED_TOKEN = "token-claimed"
FREE_TOKEN = "token-free"
CLAIMING_USER = "user-claiming"
OTHER_USER = "user-other"


@pytest.mark.parametrize("backup", REBUILT_THROUGH_A_BACKUP)
def test_backup_table_of_a_rebuild_is_gone(postgres_latest, backup):
    assert backup not in postgres_latest.schema()["tables"]


def test_no_foreign_key_references_a_backup_table(postgres_latest):
    assert pg_seed.foreign_key_targets_named(postgres_latest, "_before_") == []


def test_chat_source_access_token_key_references_the_live_tokens_table(postgres_latest):
    keys = dict(pg_seed.foreign_keys_to(postgres_latest, "tokens"))

    assert "REFERENCES tokens(token_id)" in keys["user_chat_source_access"]


@pytest.fixture
def installation_with_chat_source_access(tmp_path):
    """The files before the ``tokens`` rebuild applied, ``user_chat_source_access`` already created and in use."""
    if testdb.db_kind() != "postgres":
        pytest.skip("PostgreSQL-only repair file")
    with migration_seed.migrated_before("postgres", tmp_path, pg_seed.TOKENS_REBUILD_FILE) as scratch:
        scratch.run_migration_file(pg_seed.CHAT_SOURCE_ACCESS_FILE)
        pg_seed.add_token_owner(scratch)
        scratch.add_user(CLAIMING_USER)
        scratch.add_user(OTHER_USER)
        pg_seed.add_token(scratch, CLAIMED_TOKEN)
        pg_seed.add_token(scratch, FREE_TOKEN)
        pg_seed.add_one_shot_claim(scratch, CLAIMING_USER, CLAIMED_TOKEN)
        yield scratch


def rebuild_tokens(scratch) -> None:
    scratch.run_migration_file(pg_seed.TOKENS_REBUILD_FILE)


def chat_source_access_key(keys: dict) -> str:
    (definition,) = [text for (child, _name), text in keys.items() if child == "user_chat_source_access"]
    return definition


def test_rebuild_keeps_the_key_an_installation_already_has(installation_with_chat_source_access):
    scratch = installation_with_chat_source_access
    before = pg_seed.inbound_keys(scratch, "tokens")
    assert "REFERENCES tokens(token_id)" in chat_source_access_key(before)   # the setup really holds the key

    rebuild_tokens(scratch)

    after = pg_seed.inbound_keys(scratch, "tokens")
    assert after == before
    assert "ON DELETE RESTRICT" in chat_source_access_key(after)
    assert "tokens_before_base_dirty_scope" not in scratch.schema()["tables"]
    assert pg_seed.foreign_key_targets_named(scratch, "_before_") == []


def test_rebuild_keeps_the_rows_on_both_sides_of_the_key(installation_with_chat_source_access):
    scratch = installation_with_chat_source_access

    rebuild_tokens(scratch)

    assert pg_seed.token_ids(scratch) == {CLAIMED_TOKEN, FREE_TOKEN}
    assert pg_seed.one_shot_claims(scratch) == [(CLAIMING_USER, CLAIMED_TOKEN)]


def test_restored_key_is_enforced_against_the_rebuilt_table(installation_with_chat_source_access):
    scratch = installation_with_chat_source_access
    rebuild_tokens(scratch)

    with pytest.raises(scratch.rejection):
        pg_seed.add_one_shot_claim(scratch, OTHER_USER, "token-that-does-not-exist")
    with pytest.raises(scratch.rejection):
        pg_seed.delete_token(scratch, CLAIMED_TOKEN)

    assert pg_seed.delete_token(scratch, FREE_TOKEN) == 1
    assert pg_seed.token_ids(scratch) == {CLAIMED_TOKEN}
    assert pg_seed.one_shot_claims(scratch) == [(CLAIMING_USER, CLAIMED_TOKEN)]
