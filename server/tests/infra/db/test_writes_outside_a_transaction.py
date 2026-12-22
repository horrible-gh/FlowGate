"""Writes with no open transaction: each one is final at once. Also ``update_cas`` in both places."""
import pytest

from testkit import db


def test_write_is_visible_to_other_connections_at_once(store, items):
    items.add(1, "one")
    assert items.elsewhere(items.names) == ["one"]
    items.execute("UPDATE fgt_items SET name = ? WHERE id = ?", ["renamed", 1])
    assert items.elsewhere(items.names) == ["renamed"]


def test_later_rollback_does_not_undo_an_earlier_write(store, items):
    items.add(1, "kept")
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            items.add(2, "gone")
            raise RuntimeError("abort")
    assert items.names() == ["kept"]


def test_refused_write_leaves_the_next_one_working(store, items):
    items.add(1, "taken")
    with pytest.raises(Exception):
        items.add(2, "taken")
    items.add(3, "next")
    assert items.names() == ["taken", "next"]


def test_foreign_key_is_checked_outside_a_transaction_except_on_sqlite(store, items):
    if db.db_kind() == "sqlite":
        # Only a transaction turns the check on for its connection.
        items.add(1, "orphan", parent_id=99)
        assert items.names() == ["orphan"]
        return
    with pytest.raises(Exception, match="(?i)foreign key"):
        items.add(1, "orphan", parent_id=99)
    assert items.names() == []


def test_delete_cascades_outside_a_transaction_except_on_sqlite(store, items):
    items.add(1, "parent")
    items.add(2, "child", parent_id=1)
    items.execute("DELETE FROM fgt_items WHERE id = ?", [1])
    assert items.names() == {"sqlite": ["child"], "postgres": [], "mysql": []}[db.db_kind()]


def test_delete_cascades_inside_a_transaction(store, items):
    items.add(1, "parent")
    items.add(2, "child", parent_id=1)
    with store.transaction():
        items.execute("DELETE FROM fgt_items WHERE id = ?", [1])
        assert items.names() == []
    assert items.names() == []


def swap_name(store, item_id, expected, name):
    return store.update_cas("fgt_items", item_id, "id", "name", expected, {"name": name})


def test_compare_and_swap_outside_a_transaction_is_final_at_once(store, items):
    items.add(1, "old")
    assert swap_name(store, 1, "old", "new") is True
    assert items.elsewhere(items.names) == ["new"]


@pytest.mark.parametrize("item_id, expected", [(1, "someone else's value"), (99, "old")])
def test_compare_and_swap_answers_true_even_when_no_row_matches(store, items, item_id, expected):
    items.add(1, "old")
    assert swap_name(store, item_id, expected, "new") is True
    with store.transaction():
        assert swap_name(store, item_id, expected, "new") is True
    assert items.names() == ["old"]


def test_compare_and_swap_inside_a_transaction_goes_with_its_rollback(store, items):
    items.add(1, "old")
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            assert swap_name(store, 1, "old", "new") is True
            assert items.names() == ["new"]
            raise RuntimeError("abort")
    assert items.names() == ["old"]
