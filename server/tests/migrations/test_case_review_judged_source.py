"""The revision that adds ``test_case_reviews.judged_source``: earlier verdicts keep none, a new one can keep it."""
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
    "case_id", "scenario_id", "case_label", "check_method", "created_at", "updated_at")))
REVIEWS = sa.table("test_case_reviews", *map(sa.column, (
    "review_id", "case_id", "scenario_id", "definition_version", "verdict", "reviewer_kind", "created_at",
    "judged_source")))


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def add_review(engine, review_id, **more) -> None:
    with engine.begin() as connection:
        connection.execute(sa.insert(REVIEWS), {
            "review_id": review_id, "case_id": "case", "scenario_id": "scenario", "definition_version": 1,
            "verdict": "fail", "reviewer_kind": "ai", "created_at": STAMP, **more})


@pytest.fixture(scope="module")
def step():
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [step for step in script.walk_revisions() if step.doc == "test case review judged source"]
    return found


def test_earlier_verdicts_keep_no_source_and_a_new_one_can(step, tmp_path):
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        with engine.begin() as connection:
            connection.execute(sa.insert(SCENARIOS), {
                "scenario_id": "scenario", "flow_id": "flow", "node_key": "card", "anchor_doc_id": "document",
                "created_via": "human", "created_at": STAMP, "updated_at": STAMP})
            connection.execute(sa.insert(CASES), {
                "case_id": "case", "scenario_id": "scenario", "case_label": "TC-001", "check_method": "manual",
                "created_at": STAMP, "updated_at": STAMP})
        add_review(engine, "earlier")

        run_revisions(engine, step.revision)
        add_review(engine, "later", judged_source="{}")

        with engine.connect() as connection:
            rows = connection.execute(
                sa.select(REVIEWS.c.review_id, REVIEWS.c.judged_source).order_by(REVIEWS.c.review_id)).all()
    assert [tuple(row) for row in rows] == [("earlier", None), ("later", "{}")]
