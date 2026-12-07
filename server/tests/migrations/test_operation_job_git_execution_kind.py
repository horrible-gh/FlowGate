"""Migration 211 widens the operation_job kind CHECK by rebuilding the table without losing a job or a reference."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_operation_job as job_seed


@pytest.fixture(scope="module")
def upgraded(tmp_path_factory):
    if testdb.db_kind() != "sqlite":
        pytest.skip("the table rebuild is a SQLite file; the other engines widen the CHECK in place")
    with migration_seed.upgraded_with_rows("sqlite", tmp_path_factory.mktemp("operation-job"), job_seed.KIND_FILE,
                                           job_seed.seed_operation_jobs) as scratch:
        yield scratch


def test_jobs_written_before_the_upgrade_keep_every_stored_value(upgraded):
    old_ids = set(job_seed.OLD_JOBS)

    kept = [row for row in job_seed.stored_jobs(upgraded) if row[0] in old_ids]

    assert kept == job_seed.expected_old_jobs()


def test_rows_that_reference_a_job_still_point_at_it(upgraded):
    assert job_seed.referencing_job_ids(upgraded) == sorted(job_seed.OLD_JOBS)
    assert upgraded.foreign_key_violations() == []


def test_git_execution_kind_is_accepted_and_an_unknown_kind_is_refused(upgraded):
    job_seed.add_operation_job(upgraded, "new-git", "git_execution")

    with pytest.raises(upgraded.rejection):
        job_seed.add_operation_job(upgraded, "new-unknown", "not_a_kind")

    assert {row[0]: row[1] for row in job_seed.stored_jobs(upgraded)}["new-git"] == "git_execution"
    assert "new-unknown" not in {row[0] for row in job_seed.stored_jobs(upgraded)}


def test_job_indexes_are_recreated_by_the_rebuild(upgraded):
    indexes = {name for table, name in upgraded.schema()["indexes"] if table == "operation_job"}

    assert set(job_seed.INDEXES) <= indexes


def test_applying_the_file_again_keeps_every_job_and_reference(upgraded):
    before = job_seed.stored_jobs(upgraded)

    upgraded.run_migration_file(job_seed.KIND_FILE)

    assert job_seed.stored_jobs(upgraded) == before
    assert upgraded.foreign_key_violations() == []
