"""The 034 review-status backfill on rows the representative ones of ``test_backfill_migrations`` do not hold.

Every status the check allows and a manual document with a status pass through untouched, a legacy
empty-string status is filled, and applying the file a second time changes nothing. The databases are built
once per file and the tests only read what they hold.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_backfill_extra as extra


def build(tmp_path_factory, name, seed):
    return migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path_factory.mktemp(name),
                                             migration_seed.REVIEW_STATUS_BACKFILL_FILE, seed)


@pytest.fixture(scope="module")
def statuses(tmp_path_factory):
    """The seeded rows after the upgrade, and again after the backfill file was applied once more."""
    with build(tmp_path_factory, "review-status", extra.seed_review_rows) as scratch:
        first = extra.review_rows(scratch)
        scratch.run_migration_file(migration_seed.REVIEW_STATUS_BACKFILL_FILE)
        second = extra.review_rows(scratch)
    return first, second


@pytest.fixture(scope="module")
def empty_status(tmp_path_factory):
    if testdb.db_kind() != "sqlite":
        pytest.skip("an empty-string review status can only be written with SQLite's ignore_check_constraints")
    with build(tmp_path_factory, "review-status-empty", extra.seed_empty_status_row) as scratch:
        return extra.review_rows(scratch)


def test_every_status_the_check_allows_survives_the_backfill_with_its_update_time(statuses):
    first, _second = statuses
    kept = {doc_id: row for doc_id, row in first.items() if doc_id in extra.KEPT_DOCUMENTS}

    assert {doc_id: row[0] for doc_id, row in kept.items()} == {
        doc_id: status for doc_id, (_type, status) in extra.KEPT_DOCUMENTS.items()}
    assert {row[1] for row in kept.values()} == {extra.STAMP}


def test_manual_document_with_a_status_keeps_it(statuses):
    first, _second = statuses

    assert first["kept-manual-approved"][0] == "approved"


def test_documents_without_a_status_get_one_the_check_allows(statuses):
    first, _second = statuses

    assert {first[doc_id][0] for doc_id in extra.FILLED_DOCUMENTS} == {"pending_review"}
    assert {row[0] for row in first.values()} <= set(extra.ALLOWED_STATUSES)


def test_second_application_changes_nothing(statuses):
    first, second = statuses

    assert second == first


def test_legacy_empty_status_becomes_pending_review(empty_status):
    assert empty_status[extra.EMPTY_STATUS_DOCUMENT][0] == "pending_review"
