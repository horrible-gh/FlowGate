"""Every database history reaches a node_type CHECK that admits both 'exec' and 'join', with its rows kept.

The join-card files were renamed (218/219 -> 221/222) while the command-card files claimed the same numbers.
A database that ran the join cards under the old names gets 221/222 recorded as applied by the boot rename
repair, so file 215a holds its join cards before 216 rebuilds the CHECK and 223 widens the CHECK and puts
them back. These tests start from each history and apply the shipped files after the rename repair.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed import migrations_graph_join as graph_seed


@pytest.fixture(autouse=True)
def sqlite_only():
    if testdb.db_kind() != "sqlite":
        pytest.skip("the history folders and the table rebuilds are SQLite files")


def assert_every_node_type_is_accepted(scratch):
    assert graph_seed.accepts_node_type(scratch, "exec")
    assert graph_seed.accepts_node_type(scratch, "join")
    assert not graph_seed.accepts_node_type(scratch, "not_a_node_type")
    assert not graph_seed.hold_table_exists(scratch)


def test_database_with_join_cards_under_the_old_file_names_boots_and_keeps_them(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        scratch.apply_old_files(graph_seed.pre_merge_history(tmp_path), repair=False)
        graph_seed.seed_nodes(scratch, ("document", "gate", "custom", "join"))
        before = graph_seed.nodes(scratch)

        pairs = scratch.apply_old_files()

        assert (graph_seed.OLD_JOIN, graph_seed.JOIN) in pairs
        assert (graph_seed.OLD_LINES, graph_seed.LINES) in pairs
        assert graph_seed.nodes(scratch) == before
        assert {graph_seed.HOLD, graph_seed.COMMAND_CARDS, graph_seed.RESTORE} <= scratch.applied_files()
        assert_every_node_type_is_accepted(scratch)


def test_second_boot_of_that_database_moves_nothing_again(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        scratch.apply_old_files(graph_seed.pre_merge_history(tmp_path), repair=False)
        graph_seed.seed_nodes(scratch, ("custom", "join"))
        scratch.apply_old_files()
        before = graph_seed.nodes(scratch)

        assert scratch.apply_old_files() == []

        assert graph_seed.nodes(scratch) == before


def test_database_that_booted_the_moved_file_names_before_the_merge_keeps_its_join_cards(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        scratch.apply_old_files(graph_seed.pre_merge_history(tmp_path, moved_names=True), repair=False)
        graph_seed.seed_nodes(scratch, ("document", "custom", "join"))
        before = graph_seed.nodes(scratch)

        assert scratch.apply_old_files() == []

        assert graph_seed.nodes(scratch) == before
        assert_every_node_type_is_accepted(scratch)


def test_database_with_command_cards_keeps_them_and_takes_join_cards(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        scratch.apply_old_files(graph_seed.command_card_history(tmp_path), repair=False)
        graph_seed.seed_nodes(scratch, ("document", "gate", "exec"))
        before = graph_seed.nodes(scratch)

        assert scratch.apply_old_files() == []

        assert {graph_seed.HOLD, graph_seed.LINES, graph_seed.JOIN, graph_seed.RESTORE} <= scratch.applied_files()
        assert graph_seed.nodes(scratch) == before
        assert_every_node_type_is_accepted(scratch)


def test_new_database_takes_every_node_type(tmp_path):
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        scratch.apply_old_files()

        assert_every_node_type_is_accepted(scratch)
