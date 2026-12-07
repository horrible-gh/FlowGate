"""The 082 document-origin backfill on rows the representative ones of ``test_backfill_migrations`` do not hold.

A document that already holds half an origin is left alone, a run with an empty provider name is never a
source, and applying the file a second time changes nothing.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_backfill_extra as extra


@pytest.fixture(scope="module")
def origins(tmp_path_factory):
    """The seeded documents' origins after the upgrade, and again after the file was applied once more."""
    with migration_seed.upgraded_with_rows(
            testdb.db_kind(), tmp_path_factory.mktemp("origin-extra"),
            migration_seed.DOCUMENT_ORIGIN_BACKFILL_FILE, extra.seed_origin_rows) as scratch:
        first = extra.origin_rows(scratch)
        scratch.run_migration_file(migration_seed.DOCUMENT_ORIGIN_BACKFILL_FILE)
        second = extra.origin_rows(scratch)
    return first, second


def test_document_with_a_run_id_but_no_provider_name_is_left_as_it_is(origins):
    first, _second = origins

    assert first["ox-half"] == extra.ORIGIN_EXPECTED["ox-half"]


def test_run_with_an_empty_provider_name_is_never_a_source(origins):
    first, _second = origins

    assert first["ox-empty-name"] is None


def test_document_reached_by_a_named_run_takes_its_name_and_run_id(origins):
    first, _second = origins

    assert first["ox-named"] == extra.ORIGIN_EXPECTED["ox-named"]


def test_second_application_changes_nothing(origins):
    first, second = origins

    assert second == first
