"""Token and conversation tables of the latest schema, and the token rows that survive the chat-scope rebuild.

Scopes, check rules and delete actions are exercised by writing rows; the upgrade test seeds a token before
migration 075a rebuilds the table and reads it back afterwards.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_core_schema as core
from testkit.seed import migrations_probe as probe

CHAT_SCOPE_FILE = "075a_tokens_chat_scope.sql"


@pytest.fixture(scope="module")
def database(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("token-conversation"),
                              latest_sqlite_file) as scratch:
        scratch.add_project("p_schema")
        scratch.add_user("u_schema")
        for doc_id in ("d_participant", "d_cascade"):
            scratch.add_document("p_schema", doc_id, "draft")
        yield scratch


@pytest.fixture(scope="module")
def token_before_and_after(tmp_path_factory):
    """The seeded token as stored just before migration 075a rebuilds the table, and after every migration."""
    before = {}

    def seed(scratch):
        core.seed_token_before_chat_scope(scratch)
        before.update(core.token_snapshot(scratch))

    with migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path_factory.mktemp("token-chat-scope"),
                                           CHAT_SCOPE_FILE, seed) as scratch:
        return before, core.token_snapshot(scratch)


def test_token_table_keeps_the_columns_later_migrations_added(database):
    assert core.TOKEN_COLUMNS <= database.schema()["tables"]["tokens"]


def test_conversation_tables_and_unique_indexes_exist(database):
    schema = database.schema()

    assert core.CONVERSATION_TABLES <= set(schema["tables"])
    assert core.CONVERSATION_INDEXES <= {name for _table, name in schema["indexes"]}


@pytest.mark.parametrize(("scope", "refused"), [("workflow_decide", False), ("chat", False), ("not_a_scope", True)])
def test_token_scope_check_accepts_known_scopes_and_refuses_an_unknown_one(database, scope, refused):
    row = core.token_row(f"tok_{scope}", "p_schema", "u_schema", scope)

    assert probe.is_refused(database, "tokens", row, ("token_id",)) is refused


@pytest.mark.parametrize(("read", "viewed", "refused"), [(3, 3, False), (3, 2, False), (2, 3, True)])
def test_participant_cannot_have_viewed_further_than_it_read(database, read, viewed, refused):
    row = core.participant_row("d_participant", "user:u", read=read, viewed=viewed)

    assert probe.is_refused(database, "conversation_participants", row, ("doc_id", "participant_key")) is refused


def test_turns_follow_their_document_when_it_is_deleted(database):
    core.add_turn(database, "d_cascade")
    assert probe.count_rows(database, "conversation_turns", doc_id="d_cascade") == 1

    core.delete_document(database, "d_cascade")

    assert probe.count_rows(database, "conversation_turns", doc_id="d_cascade") == 0


def test_deleting_a_provider_keeps_its_tokens_without_the_provider(database):
    core.add_token_with_provider(database, "tok_provider", "p_schema", "u_schema", "prov_removed")

    core.delete_provider(database, "prov_removed")

    assert core.token_provider(database, "tok_provider") == [{"provider_id": None}]


def test_token_written_before_the_chat_scope_rebuild_keeps_every_column_and_value(token_before_and_after):
    before, after = token_before_and_after

    assert {name: before[name] for name in core.OLD_TOKEN_KEPT} == core.OLD_TOKEN_KEPT
    assert before["issued_to"] == "u_chat" and before["expires_at"] is not None
    assert set(before) <= set(after)
    assert {name: after[name] for name in before} == before


def test_token_columns_the_chat_scope_rebuild_added_start_empty(token_before_and_after):
    before, after = token_before_and_after

    assert {name: after[name] for name in core.CHAT_SCOPE_ADDED} == dict.fromkeys(core.CHAT_SCOPE_ADDED)
    assert not set(core.CHAT_SCOPE_ADDED) & set(before)
