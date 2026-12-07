"""Group archive columns (migration 170): existing Flows keep their rows and start unarchived."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_core_schema as core

ARCHIVE_FILE = "170_group_flow_archive.sql"


@pytest.fixture(scope="module")
def flows(tmp_path_factory):
    """``(rows before, rows after, archive columns after)`` of the seeded Flows around the upgrade."""
    before = {}

    def seed(scratch):
        core.seed_flows(scratch)
        before["rows"] = core.flow_rows(scratch)

    with migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path_factory.mktemp("flow-archive"),
                                           ARCHIVE_FILE, seed) as scratch:
        return before["rows"], core.flow_rows(scratch), core.flow_archive_rows(scratch)


def test_existing_flows_keep_their_title_status_and_update_time(flows):
    before, after, _archive = flows

    assert len(before) == len(core.FLOW_IDS)
    assert after == before


def test_existing_flows_start_unarchived_and_unrestored(flows):
    _before, _after, archive = flows

    assert archive == [(None, None, None)] * len(core.FLOW_IDS)
