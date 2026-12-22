"""AI provider tombstones (migration 165): existing rows survive the upgrade, live names stay unique per owner
and a deleted provider frees its name for the same owner.

The database is migrated up to the file, seeded with providers, then migrated to the latest schema once per file.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_ai_providers as providers

TOMBSTONE_FILE = "165_ai_provider_tombstones.sql"


@pytest.fixture(scope="module")
def upgraded(tmp_path_factory):
    """``(database, rows before, rows after, tombstone marks after)`` around the upgrade."""
    kind = testdb.db_kind()
    workdir = tmp_path_factory.mktemp("provider-tombstones")
    with migration_seed.open_scratch(kind, workdir) as scratch:
        scratch.apply_old_files(migration_seed.directory_before(kind, workdir, TOMBSTONE_FILE))
        providers.seed_providers(scratch)
        before = providers.snapshot(scratch)
        scratch.apply_old_files()
        yield scratch, before, providers.snapshot(scratch), providers.deleted_marks(scratch)


def test_existing_providers_keep_every_column_and_stay_live(upgraded):
    _scratch, before, after, marks = upgraded

    assert after == before
    assert set(marks.values()) == {None}


def test_live_provider_names_stay_unique_per_owner_scope(upgraded):
    scratch = upgraded[0]

    with pytest.raises(scratch.rejection):
        providers.add_provider(scratch, "dup-system", "Original System")
    with pytest.raises(scratch.rejection):
        providers.add_provider(scratch, "dup-user", "Original User", providers.OWNER)

    assert [row["provider_id"] for row in providers.snapshot(scratch)
            if row["provider_id"].startswith("dup-")] == []


def test_deleted_provider_frees_its_name_for_the_same_owner(upgraded):
    scratch = upgraded[0]

    providers.tombstone(scratch, "prov-system-freed")
    providers.add_provider(scratch, "reused-system", "Freed System")
    providers.tombstone(scratch, "prov-user-freed")
    providers.add_provider(scratch, "reused-user", "Freed User", providers.OWNER)

    names = [row["name"] for row in providers.snapshot(scratch)
             if row["provider_id"] in {"reused-system", "reused-user"}]
    assert sorted(names) == ["Freed System", "Freed User"]


def test_second_boot_leaves_the_provider_rows_and_tombstones_as_they_are(upgraded):
    scratch = upgraded[0]
    rows, marks = providers.snapshot(scratch), providers.deleted_marks(scratch)

    assert scratch.apply_old_files() == []

    assert (providers.snapshot(scratch), providers.deleted_marks(scratch)) == (rows, marks)
