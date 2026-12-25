"""The revision that adds ``test_cases.retest_of``: earlier cases stay with none, a new one can name a case."""
import os

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory

from db_migration.engine import create_migration_engine
from db_migration.revisions import alembic_config
from db_migration.runner import run_revisions
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
STAMP = "2026-01-01T00:00:00Z"
SCENARIOS = sa.table("test_scenarios", *map(sa.column, (
    "scenario_id", "flow_id", "node_key", "anchor_doc_id", "created_via", "created_at", "updated_at")))
CASES = sa.table("test_cases", *map(sa.column, (
    "case_id", "scenario_id", "case_label", "check_method", "created_at", "updated_at", "retest_of")))


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def add_case(engine, case_id, **more) -> None:
    with engine.begin() as connection:
        connection.execute(sa.insert(CASES), {
            "case_id": case_id, "scenario_id": "scenario", "case_label": case_id, "check_method": "manual",
            "created_at": STAMP, "updated_at": STAMP, **more})


@pytest.fixture(scope="module")
def step():
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [step for step in script.walk_revisions() if step.doc == "test case retest of"]
    return found


def test_earlier_cases_name_none_and_a_new_one_can(step, tmp_path):
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        with engine.begin() as connection:
            connection.execute(sa.insert(SCENARIOS), {
                "scenario_id": "scenario", "flow_id": "flow", "node_key": "card", "anchor_doc_id": "document",
                "created_via": "human", "created_at": STAMP, "updated_at": STAMP})
        add_case(engine, "earlier")

        run_revisions(engine, step.revision)
        add_case(engine, "later", retest_of="earlier")

        with engine.connect() as connection:
            rows = connection.execute(sa.select(CASES.c.case_id, CASES.c.retest_of).order_by(CASES.c.case_id)).all()
    assert [tuple(row) for row in rows] == [("earlier", None), ("later", "earlier")]
