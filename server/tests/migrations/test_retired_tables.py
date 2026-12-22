"""Migration 247 drops the retired tables and views, whether or not they still hold rows."""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_core_schema as core
from testkit.seed import migrations_probe as probe

DROP_FILE = "247_drop_retired_tables.sql"


@pytest.fixture(scope="module")
def upgrade(tmp_path_factory):
    """``(rows per retired table before, tables after, views after, documents kept)`` around the upgrade."""
    before = {}

    def seed(scratch):
        core.seed_retired_tables(scratch)
        before.update({table: probe.count_rows(scratch, table) for table in core.RETIRED_ROWS})
        assert core.RETIRED_VIEWS <= core.view_names(scratch)

    with migration_seed.upgraded_with_rows(testdb.db_kind(), tmp_path_factory.mktemp("retired-tables"),
                                           DROP_FILE, seed) as scratch:
        kept = probe.count_rows(scratch, "documents", doc_id="tv_retired")
        return before, set(scratch.schema()["tables"]), core.view_names(scratch), kept


def test_tables_holding_rows_are_dropped(upgrade):
    before, tables, _views, _kept = upgrade

    assert before == {table: 1 for table in core.RETIRED_ROWS}
    assert sorted(tables & set(core.RETIRED_ROWS)) == []


def test_progress_views_are_dropped(upgrade):
    _before, _tables, views, _kept = upgrade

    assert sorted(views & core.RETIRED_VIEWS) == []


def test_document_of_a_dropped_scenario_stays(upgrade):
    _before, _tables, _views, kept = upgrade

    assert kept == 1
