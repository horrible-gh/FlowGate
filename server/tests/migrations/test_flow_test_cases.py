"""The revision that adds the Flow's test cases: earlier cases name none, and a group name is taken once in a Flow."""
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


def table(name, *columns):
    return sa.table(name, *map(sa.column, columns))


SCENARIOS = table("test_scenarios", "scenario_id", "flow_id", "node_key", "anchor_doc_id", "created_via", "created_at",
                  "updated_at")
CASES = table("test_cases", "case_id", "scenario_id", "case_label", "check_method", "created_at", "updated_at",
              "flow_case_id")
GROUPS = table("flow_test_case_groups", "case_group_id", "flow_id", "name", "created_at", "updated_at")
FLOW_CASES = table("flow_test_cases", "flow_case_id", "flow_id", "case_group_id", "title", "check_method", "created_at",
                   "updated_at")


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture(scope="module")
def step():
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [step for step in script.walk_revisions() if step.doc == "flow test cases"]
    return found


def test_earlier_cases_name_no_flow_case_and_a_later_one_can(step, tmp_path):
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)

        def add(into, **row):
            with engine.begin() as connection:
                connection.execute(sa.insert(into), {**row, "created_at": STAMP, "updated_at": STAMP})

        add(SCENARIOS, scenario_id="scenario", flow_id="flow", node_key="card", anchor_doc_id="document",
            created_via="human")
        add(CASES, case_id="earlier", scenario_id="scenario", case_label="1", check_method="manual")

        run_revisions(engine, step.revision)
        add(GROUPS, case_group_id="group", flow_id="flow", name="Login")
        add(GROUPS, case_group_id="elsewhere", flow_id="other", name="Login")
        with pytest.raises(sa.exc.IntegrityError):
            add(GROUPS, case_group_id="again", flow_id="flow", name="Login")
        add(FLOW_CASES, flow_case_id="case", flow_id="flow", case_group_id="group", title="Sign in " * 100,
            check_method="manual")      # as long as the title of a card's case may be
        add(CASES, case_id="later", scenario_id="scenario", case_label="2", check_method="manual", flow_case_id="case")

        with engine.connect() as connection:
            rows = connection.execute(sa.select(CASES.c.case_id, CASES.c.flow_case_id).order_by(CASES.c.case_id)).all()
    assert [tuple(row) for row in rows] == [("earlier", None), ("later", "case")]
