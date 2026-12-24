"""The revision that adds the subflow cards: every card and arrow from before stays, the three new kinds are taken and
the cards inside a subflow are recorded beside the draft and the revisions."""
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
from testkit.seed import migrations_subflow as graph

KIND = testdb.db_kind()
NEW_TABLES = {"graph_draft_subflow_members", "graph_revision_subflow_members", "graph_subflow_viewports"}
VERSION = sa.table("alembic_version", sa.column("version_num"))


def target_of(scratch) -> Target:
    if scratch.kind == "sqlite":
        return Target("sqlite", path=str(scratch.path))
    address = testdb.parse_dsn(scratch.kind, os.environ[testdb.DB_DSN_ENV[scratch.kind]])
    return Target(scratch.kind, **{**address, "database": scratch.database})


@pytest.fixture(scope="module")
def step():
    script = ScriptDirectory.from_config(alembic_config())
    [found] = [item for item in script.walk_revisions() if item.doc == "subflow cards"]
    return found


@pytest.fixture(scope="module")
def upgraded(step, tmp_path_factory):
    """``(scratch, engine, rows before, rows after)`` around the revision."""
    with migration_seed.open_scratch(KIND, tmp_path_factory.mktemp("subflow-cards")) as scratch:
        engine = create_migration_engine(target_of(scratch))
        with limits.session_prep():
            run_revisions(engine, step.down_revision)
        graph.seed_definition(scratch)
        before = graph.rows(scratch)
        with pytest.raises(scratch.rejection):
            graph.add_card(scratch, "too-early", "subflow", 50)
        scratch.close()
        run_revisions(engine, step.revision)
        yield scratch, engine, before, graph.rows(scratch)


def test_every_card_and_arrow_from_before_stays(upgraded):
    _scratch, _engine, before, after = upgraded

    cards, arrows = len(graph.EARLIER_TYPES), len(graph.EARLIER_TYPES) - 1
    assert {table: len(found) for table, found in after.items()} == {
        "graph_draft_nodes": cards, "graph_draft_edges": arrows,
        "graph_revision_nodes": 2 * cards, "graph_revision_edges": 2 * arrows}
    assert after == before


def test_new_tables_stand_and_no_replacement_is_left(upgraded):
    tables = set(upgraded[0].schema()["tables"])

    assert NEW_TABLES <= tables
    assert not {"graph_draft_nodes_new", "graph_revision_nodes_new"} & tables


@pytest.mark.parametrize("revision_no", [None, 2], ids=["draft", "revision"])
@pytest.mark.parametrize("node_type", [*graph.SUBFLOW_TYPES, *graph.EARLIER_TYPES])
def test_listed_node_type_is_stored(upgraded, node_type, revision_no):
    ordinal = 100 + [*graph.SUBFLOW_TYPES, *graph.EARLIER_TYPES].index(node_type)

    graph.add_card(upgraded[0], f"stored-{node_type}", node_type, ordinal, revision_no)


@pytest.mark.parametrize("revision_no", [None, 1], ids=["draft", "revision"])
def test_unknown_node_type_is_refused(upgraded, revision_no):
    with pytest.raises(upgraded[0].rejection):
        graph.add_card(upgraded[0], "refused", "unknown", 200, revision_no)


@pytest.mark.parametrize("revision_no", [None, 1], ids=["draft", "revision"])
def test_a_card_is_inside_one_subflow_only(upgraded, revision_no):
    graph.put_inside(upgraded[0], "gate", "first", revision_no)

    with pytest.raises(upgraded[0].rejection):
        graph.put_inside(upgraded[0], "gate", "second", revision_no)
    with pytest.raises(upgraded[0].rejection):
        graph.put_inside(upgraded[0], "no-such-card", "first", revision_no)


def test_a_viewport_needs_a_zoom_above_zero(upgraded):
    graph.look_inside(upgraded[0], "first", 0.5)

    with pytest.raises(upgraded[0].rejection):
        graph.look_inside(upgraded[0], "second", 0)


def test_revision_can_run_again_when_its_version_was_not_recorded(upgraded, step):
    scratch, engine, *_rows = upgraded
    before = graph.rows(scratch), graph.members(scratch)
    scratch.close()
    with engine.begin() as connection:
        connection.execute(sa.update(VERSION).values(version_num=step.down_revision))

    assert [item.revision for item in run_revisions(engine, step.revision)] == [step.revision]

    assert (graph.rows(scratch), graph.members(scratch)) == before


def test_a_deleted_flow_leaves_no_row_behind(step, tmp_path):
    with migration_seed.open_scratch(KIND, tmp_path) as scratch:
        with limits.session_prep():
            run_revisions(create_migration_engine(target_of(scratch)), step.revision)
        graph.seed_definition(scratch)
        graph.put_inside(scratch, "gate", "first")
        graph.put_inside(scratch, "gate", "first", 1)
        graph.look_inside(scratch, "first", 1)

        graph.delete_flow(scratch)

        assert graph.members(scratch) == 0
        assert not any(graph.rows(scratch).values())
        assert scratch.query("SELECT user_id FROM graph_subflow_viewports") == []
