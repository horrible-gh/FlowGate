"""The revision that adds the approval kind ``all_judged``: earlier rows stay, and only the listed kinds are taken."""
import os

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from sqlalchemy.exc import DBAPIError

from db_migration.engine import create_migration_engine
from db_migration.revisions import alembic_config
from db_migration.runner import run_revisions
from db_migration.target import Target
from testkit import db as testdb
from testkit.plugin import limits
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
STAMP = "2026-01-01T00:00:00Z"
EARLIER_KINDS = ("review_pass", "review_exhausted_continue", "no_review", "human", "migrated")
INDEX = ("test_scenario_approvals", "idx_test_scenario_approvals_scenario")
SCENARIOS = sa.table("test_scenarios", *map(sa.column, (
    "scenario_id", "flow_id", "node_key", "anchor_doc_id", "created_via", "created_at", "updated_at")))
APPROVALS = sa.table("test_scenario_approvals", *map(sa.column, (
    "snapshot_id", "scenario_id", "change_seq", "approval_kind", "cases", "approved_by", "approved_at")))
VERSION = sa.table("alembic_version", sa.column("version_num"))


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


def approve(engine, snapshot, kind, *, scenario="scenario", change_seq=0) -> None:
    with engine.begin() as connection:
        connection.execute(sa.insert(APPROVALS), {
            "snapshot_id": snapshot, "scenario_id": scenario, "change_seq": change_seq, "approval_kind": kind,
            "cases": '[{"case": "TC-001"}]', "approved_by": None, "approved_at": STAMP})


def approvals(engine) -> list:
    with engine.connect() as connection:
        return connection.execute(sa.select(APPROVALS).order_by(APPROVALS.c.snapshot_id)).all()


@pytest.fixture(scope="module")
def revision() -> str:
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [step.revision for step in script.walk_revisions() if step.doc == "test scenario approval all judged"]
    return found


@pytest.fixture(scope="module")
def upgraded(revision, tmp_path_factory):
    """``(scratch, engine, rows before, rows after)`` around the revision."""
    with migration_seed.open_scratch(KIND, tmp_path_factory.mktemp("approval-kinds")) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, "baseline")
        with engine.begin() as connection:
            connection.execute(sa.insert(SCENARIOS), {
                "scenario_id": "scenario", "flow_id": "flow", "node_key": "card", "anchor_doc_id": "document",
                "created_via": "human", "created_at": STAMP, "updated_at": STAMP})
        for number, kind in enumerate(EARLIER_KINDS):
            approve(engine, f"before-{number}", kind, change_seq=number)
        with pytest.raises(DBAPIError):
            approve(engine, "too-early", "all_judged")
        before = approvals(engine)
        run_revisions(engine, revision)
        yield scratch, engine, before, approvals(engine)


def test_rows_from_before_stay_as_they_are(upgraded):
    _scratch, _engine, before, after = upgraded

    assert len(before) == len(EARLIER_KINDS)
    assert after == before


@pytest.mark.parametrize("kind", ["all_judged", *EARLIER_KINDS])
def test_listed_kind_is_stored(upgraded, kind):
    approve(upgraded[1], f"stored-{kind}", kind)

    assert [row.approval_kind for row in approvals(upgraded[1]) if row.snapshot_id == f"stored-{kind}"] == [kind]


@pytest.mark.parametrize("wrong", [{"kind": "unknown"}, {"change_seq": -1}], ids=["kind", "change_seq"])
def test_row_that_breaks_a_rule_is_refused(upgraded, wrong):
    before = approvals(upgraded[1])

    with pytest.raises(DBAPIError):
        approve(upgraded[1], "refused", **{"kind": "all_judged", **wrong})

    assert approvals(upgraded[1]) == before


def test_approval_still_needs_its_scenario(upgraded):
    scratch, engine, *_rows = upgraded
    if scratch.kind == "sqlite":   # the migration engine turns the enforcement off
        assert scratch.foreign_key_targets("test_scenario_approvals") == {"test_scenarios"}
        return

    with pytest.raises(DBAPIError):
        approve(engine, "refused", "all_judged", scenario="no-such-scenario")


def test_index_is_still_there(upgraded):
    assert INDEX in upgraded[0].schema()["indexes"]


def test_revision_can_run_again_when_its_version_was_not_recorded(upgraded, revision):
    _scratch, engine, *_rows = upgraded
    before = approvals(engine)
    with engine.begin() as connection:
        connection.execute(sa.update(VERSION).values(version_num="baseline"))

    assert [step.revision for step in run_revisions(engine, revision)] == [revision]

    assert approvals(engine) == before
