"""PostgreSQL keeps the conversation and work plan document types and can still add one (files 046a and 189).

Migrations 023 and 025 rebuild document_types with explicit ids and leave the id sequence at 1. File 046a moves
the sequence past the highest id before the seeds that insert without an id; 189 puts back conversation and
work plan types a database lost before that fix. PostgreSQL only; the repair files run on their own are in
test_backfill_migrations.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_pg_repairs as pg_seed

LATER_SEEDS = {"CH", "WP", "T2", "TR2"}


@pytest.fixture
def postgres_only():
    if testdb.db_kind() != "postgres":
        pytest.skip("PostgreSQL-only repair file")


def test_new_database_keeps_conversation_and_work_plan_types_with_three_names_each(postgres_latest):
    assert pg_seed.type_name_counts(postgres_latest, ("CH", "WP")) == {"CH": 3, "WP": 3}


def test_new_database_hands_out_an_unused_id_to_a_new_type(postgres_latest):
    highest = pg_seed.max_type_id(postgres_latest)

    assert pg_seed.add_system_document_type(postgres_latest, "ZZ") > highest


def test_database_that_stopped_at_113_recovers_through_046a_and_189(postgres_only, tmp_path):
    before_113 = pg_seed.folder_without(tmp_path, "stuck", before=pg_seed.DOCUMENT_TYPES_STOP,
                                        skip=pg_seed.REALIGN_FILE)
    everything_but_046a = pg_seed.folder_without(tmp_path, "without-046a", before="999",
                                                 skip=pg_seed.REALIGN_FILE)
    with migration_seed.open_scratch("postgres", tmp_path) as scratch:
        scratch.apply_old_files(before_113)
        assert not ({"CH", "WP"} & pg_seed.system_type_codes(scratch))
        with pytest.raises(Exception, match="duplicate key"):
            scratch.apply_old_files(everything_but_046a)

        scratch.apply_old_files()

        assert LATER_SEEDS <= pg_seed.system_type_codes(scratch)
        assert scratch.document_types_next_id() > pg_seed.max_type_id(scratch)
