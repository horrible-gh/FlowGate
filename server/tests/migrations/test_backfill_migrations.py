"""Data backfills inside migration files, and the repair files that ship for one engine only.

A backfill starts from rows that exist *before* its file runs, so each fixture migrates a scratch
database up to the file before the backfill, seeds representative rows (``testkit.seed.migrations``),
and lets the product's migrator apply everything after. The 034, 082 and 032 databases are built once
per file and their tests only read them; the SQLite 114 and PostgreSQL 046a/189 tests each build
their own database. They run on the engine selected with ``--db`` (SQLite by default).
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import (
    DOCUMENT_ORIGIN_EXPECTED, RESULT_DOC_EXPECTED, REVIEW_STATUS_EXPECTED, REVIEW_STATUS_ROWS)

STAMP = "2026-01-01T00:00:00Z"


def build(tmp_path_factory, name, first_file, seed):
    return migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path_factory.mktemp(name), first_file, seed)


# The fixtures read what they need and drop the database at once: scratch files are large and the disk is small.

@pytest.fixture(scope="module")
def review_statuses(tmp_path_factory):
    with build(tmp_path_factory, "backfill-034", migration_seed.REVIEW_STATUS_BACKFILL_FILE,
               migration_seed.seed_review_status_rows) as scratch:
        return {row["doc_id"]: row for row in scratch.query(
            "SELECT doc_id, doc_review_status, updated_at FROM documents WHERE project_id = 'p_review'")}


@pytest.fixture(scope="module")
def document_origins(tmp_path_factory):
    with build(tmp_path_factory, "backfill-082", migration_seed.DOCUMENT_ORIGIN_BACKFILL_FILE,
               migration_seed.seed_document_origin_rows) as scratch:
        rows = scratch.query("SELECT doc_id, origin_provider_name AS provider, origin_ai_run_id AS run_id "
                             "FROM documents WHERE project_id = 'p_origin'")
    return {row["doc_id"]: None if row["provider"] is None and row["run_id"] is None
            else (row["provider"], row["run_id"]) for row in rows}


@pytest.fixture(scope="module")
def result_docs(tmp_path_factory):
    with build(tmp_path_factory, "backfill-032", migration_seed.RESULT_DOC_BACKFILL_FILE,
               migration_seed.seed_result_doc_rows) as scratch:
        return {row["id"]: row["result_doc_id"] for row in scratch.query(
            "SELECT id, result_doc_id FROM workflow_sequence_items")}


# ── 034: legacy documents without a review status ───────────────────────────────────────────────

def test_documents_without_a_review_status_become_pending_review(review_statuses):
    assert {doc_id: row["doc_review_status"] for doc_id, row in review_statuses.items()} == REVIEW_STATUS_EXPECTED


def test_backfilled_documents_get_a_new_update_time_and_the_others_keep_theirs(review_statuses):
    changed = {doc_id for doc_id, row in review_statuses.items() if row["updated_at"] != STAMP}

    assert changed == {doc_id for doc_id, status in REVIEW_STATUS_EXPECTED.items()
                       if status == "pending_review"}


def test_every_representative_review_row_was_seeded(review_statuses):
    assert set(review_statuses) == set(REVIEW_STATUS_ROWS)


# ── 082: document origin from the AI runs that reached the document ─────────────────────────────

def test_document_origin_is_copied_from_the_earliest_named_run_that_reached_it(document_origins):
    assert document_origins == DOCUMENT_ORIGIN_EXPECTED


def test_a_document_whose_id_only_starts_like_a_reached_one_gets_no_origin(document_origins):
    assert document_origins["do-prefix"] is None
    assert document_origins["do-prefix-longer"] == ("Provider Prefix", "run_prefix")


def test_an_existing_origin_snapshot_is_never_overwritten(document_origins):
    assert document_origins["do-kept"] == ("Kept Provider", "run_kept")


# ── 032: result_doc_id of workflow sequence items ───────────────────────────────────────────────

def test_item_takes_the_registered_doc_of_its_newest_result_by_result_id(result_docs):
    assert result_docs[1] == RESULT_DOC_EXPECTED[1] == "wf-new"


def test_item_with_one_result_takes_that_doc_and_item_without_results_stays_empty(result_docs):
    assert (result_docs[2], result_docs[3]) == ("wf-single", None)


# ── SQLite-only repair 114: user_chat_source_access points at tokens again ──────────────────────

@pytest.fixture
def through_114(tmp_path):
    """SQLite with the files up to and including 114 applied: later files rebuild this table again."""
    with migration_seed.migrated_before("sqlite", tmp_path, "115") as scratch:
        yield scratch


def test_repaired_chat_source_access_table_references_users_and_tokens(through_114):
    assert through_114.foreign_key_targets("user_chat_source_access") == {"users", "tokens"}


def test_repaired_chat_source_access_table_accepts_a_write_and_keeps_its_index(through_114):
    through_114.add_user("u_chat")

    through_114.add_chat_source_access("u_chat", "edit")

    rows = through_114.query("SELECT source_access_mode AS mode FROM user_chat_source_access WHERE user_id = ?",
                             ["u_chat"])
    assert [row["mode"] for row in rows] == ["edit"]
    assert ("user_chat_source_access", "idx_ucsa_one_shot_token_id") in through_114.schema()["indexes"]


# ── PostgreSQL-only repairs 046a and 189: the document_types sequence and the lost CH / WP rows ──

REALIGN_FILE = "046a_pg_document_types_sequence_realign.sql"
REPAIR_FILE = "189_repair_pg_conversation_work_plan_doctypes.sql"


def max_type_id(scratch):
    return scratch.query("SELECT MAX(id) AS n FROM document_types")[0]["n"]


def test_sequence_left_behind_the_highest_id_is_moved_past_it(postgres_latest):
    postgres_latest.move_document_types_sequence(1)

    postgres_latest.run_migration_file(REALIGN_FILE)

    assert postgres_latest.document_types_next_id() == max_type_id(postgres_latest) + 1


def test_sequence_already_ahead_is_never_moved_back(postgres_latest):
    ahead = max_type_id(postgres_latest) + 1000
    postgres_latest.move_document_types_sequence(ahead)

    postgres_latest.run_migration_file(REALIGN_FILE)

    assert postgres_latest.document_types_next_id() == ahead


def test_missing_conversation_and_work_plan_types_are_seeded_with_three_names(postgres_latest):
    postgres_latest.delete_system_document_types(["CH", "WP"])

    postgres_latest.run_migration_file(REPAIR_FILE)

    rows = postgres_latest.query(
        "SELECT t.type_code AS code, n.locale AS locale FROM document_types t "
        "JOIN document_type_names n ON n.document_type_id = t.id "
        "WHERE t.project_id IS NULL AND t.type_code IN ('CH', 'WP')")
    assert {(row["code"], row["locale"]) for row in rows} == {
        (code, locale) for code in ("CH", "WP") for locale in ("ko", "ja", "en")}


def test_repair_leaves_present_types_and_their_edited_names_alone(postgres_latest):
    postgres_latest.rename_system_document_type("WP", "en", "Edited Plan")
    before = postgres_latest.query("SELECT id FROM document_types WHERE project_id IS NULL AND type_code = 'WP'")

    postgres_latest.run_migration_file(REPAIR_FILE)

    after = postgres_latest.query("SELECT id FROM document_types WHERE project_id IS NULL AND type_code = 'WP'")
    names = postgres_latest.query(
        "SELECT n.type_name AS name FROM document_type_names n WHERE n.locale = 'en' AND n.document_type_id = ?",
        [before[0]["id"]])
    assert after == before
    assert [row["name"] for row in names] == ["Edited Plan"]
