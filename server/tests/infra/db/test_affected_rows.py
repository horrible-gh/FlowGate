"""The affected-row count of a write, on the run's database and for every answer a driver may give."""
from types import SimpleNamespace

import pytest

from testkit import db
from testkit.fakes import infra_db


@pytest.fixture
def three(items):
    assert items.add_counted((1, "a"), (2, "b"), (3, "c")) == 3
    return items


def test_insert_reports_its_rows(items):
    assert items.add_counted((1, "a")) == 1
    assert items.add_counted((2, "b"), (3, "c")) == 2


def test_update_and_delete_report_the_rows_they_reach(three):
    assert three.affected("UPDATE fgt_items SET note = ? WHERE id >= ?", ["x", 2]) == 2
    assert three.affected("UPDATE fgt_items SET note = ? WHERE id = ?", ["x", 99]) == 0
    assert three.affected("DELETE FROM fgt_items WHERE id >= ?", [2]) == 2
    assert three.affected("DELETE FROM fgt_items WHERE id >= ?", [2]) == 0


def test_update_to_the_same_value_counts_matched_rows_except_on_mysql(three):
    # MySQL counts changed rows, the others matched rows.
    expected = {"sqlite": 3, "postgres": 3, "mysql": 0}[db.db_kind()]
    assert three.affected("UPDATE fgt_items SET note = ?", ["same"]) == 3
    assert three.affected("UPDATE fgt_items SET note = ?", ["same"]) == expected


def test_counted_write_without_a_transaction_is_final_at_once(items):
    items.add_counted((1, "a"))
    assert items.elsewhere(items.names) == ["a"]


def test_counted_write_joins_the_open_transaction(store, items):
    with pytest.raises(RuntimeError, match="abort"):
        with store.transaction():
            assert items.add_counted((1, "a")) == 1
            raise RuntimeError("abort")
    assert items.names() == []


def cursor(rowcount):
    return SimpleNamespace(rowcount=rowcount)


@pytest.mark.parametrize("result, cursor_rowcount, expected", [
    (cursor(2), 7, 2),
    (cursor(0), 7, 0),
    (cursor(None), 7, 7),
    (None, 7, 7),
    (5, 7, 7),
    (5, None, 5),
    (cursor("3"), None, 3),
    (cursor(2.7), None, 2),
])
def test_count_is_the_first_one_the_driver_answers(result, cursor_rowcount, expected):
    assert infra_db.affected_with(result, cursor_rowcount) == expected


@pytest.mark.parametrize("result, cursor_rowcount, message", [
    (None, None, "did not expose"),
    (cursor("abc"), None, "did not expose"),
    (cursor(float("nan")), None, "did not expose"),
    (cursor(-1), None, "unknown affected row count"),
    (cursor(-1), 7, "unknown affected row count"),
    (None, -1, "unknown affected row count"),
])
def test_count_the_driver_does_not_know_is_an_error(result, cursor_rowcount, message):
    with pytest.raises(RuntimeError, match=message):
        infra_db.affected_with(result, cursor_rowcount)


def test_infinite_count_is_not_turned_into_the_row_count_error():
    with pytest.raises(OverflowError):
        infra_db.affected_with(cursor(float("inf")))
