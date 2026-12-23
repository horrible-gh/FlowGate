"""The revision that drops the retired tables and views, whether or not they still hold rows."""
import os

import pytest
from alembic.script import ScriptDirectory

from db_migration.engine import create_migration_engine
from db_migration.revisions import alembic_config
from db_migration.runner import run_revisions
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_core_schema as core
from testkit.seed import migrations_probe as probe


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture(scope="module")
def step():
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [step for step in script.walk_revisions() if step.doc == "drop retired tables"]
    return found


@pytest.fixture(scope="module")
def upgrade(step, tmp_path_factory):
    """``(rows per retired table before, tables after, views after, documents kept)`` around the revision."""
    with migration_seed.open_scratch(testdb.db_kind(), tmp_path_factory.mktemp("retired-tables")) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        core.seed_retired_tables(scratch)
        before = {table: probe.count_rows(scratch, table) for table in core.RETIRED_ROWS}
        assert core.RETIRED_VIEWS <= core.view_names(scratch)
        run_revisions(engine, step.revision)
        kept = probe.count_rows(scratch, "documents", doc_id="tv_retired")
        yield before, set(scratch.schema()["tables"]), core.view_names(scratch), kept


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
