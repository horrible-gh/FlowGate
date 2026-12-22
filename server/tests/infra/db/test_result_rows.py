"""The shape of a read: plain dicts, the column order of the statement and the values the driver gives."""
from datetime import datetime
from decimal import Decimal

import pytest

from testkit import db

SEEN_AT = "2026-01-05 09:30:00"


@pytest.fixture(params=["outside", "inside"])
def place(request, store):
    """Runs the test's reads outside a transaction and inside one."""
    if request.param == "outside":
        yield
        return
    with store.transaction():
        yield


@pytest.fixture
def filled(items):
    items.add(1, "parent", amount=2 ** 40, ratio=0.5, flag=True, seen_at=SEEN_AT, note="text")
    items.add(2, "child", parent_id=1, amount=1)
    return items


def by_kind(sqlite, postgres, mysql):
    return {"sqlite": sqlite, "postgres": postgres, "mysql": mysql}[db.db_kind()]


def test_rows_are_dicts_in_the_order_of_the_statement(filled, place):
    found = filled.rows("SELECT name, id, note FROM fgt_items ORDER BY id DESC")
    assert [isinstance(row, dict) for row in found] == [True, True]
    assert [list(row.items()) for row in found] == [
        [("name", "child"), ("id", 2), ("note", None)], [("name", "parent"), ("id", 1), ("note", "text")]]


def test_one_row_is_a_dict_and_a_star_keeps_the_table_order(filled, place):
    found = filled.row("SELECT * FROM fgt_items ORDER BY id")
    assert isinstance(found, dict)
    assert list(found) == ["id", "parent_id", "name", "amount", "ratio", "flag", "seen_at", "note"]


def test_no_row_is_none_and_an_empty_list(filled, place):
    assert filled.row("SELECT id FROM fgt_items WHERE id = ?", [99]) is None
    assert len(filled.rows("SELECT id FROM fgt_items WHERE id = ?", [99])) == 0


def test_values_keep_the_type_the_driver_gives(filled, place):
    found = filled.row("SELECT id, name, amount, ratio, flag, seen_at, parent_id FROM fgt_items WHERE id = ?", [1])
    moment = datetime(2026, 1, 5, 9, 30)
    expected = {"id": 1, "name": "parent", "amount": 2 ** 40, "ratio": 0.5, "flag": by_kind(1, True, 1),
                "seen_at": by_kind(SEEN_AT, moment, moment), "parent_id": None}
    assert found == expected
    assert {key: type(value) for key, value in found.items()} == {key: type(value) for key, value in expected.items()}


def test_aggregates_keep_the_type_the_driver_gives(filled, place):
    found = filled.row("SELECT COUNT(*) AS n, SUM(amount) AS total, MAX(ratio) AS top FROM fgt_items")
    total = 2 ** 40 + 1
    assert found == {"n": 2, "total": total, "top": 0.5}
    assert [type(found["n"]), type(found["top"])] == [int, float]
    assert type(found["total"]) is by_kind(int, Decimal, Decimal)


def test_column_name_used_twice_follows_the_rule_of_the_database(filled, place):
    sql = ("SELECT c.id, c.name, p.name FROM fgt_items c JOIN fgt_items p ON p.id = c.parent_id")
    # SQLite keeps the first value, PostgreSQL the last one, MySQL both.
    expected = by_kind({"id": 2, "name": "child"}, {"id": 2, "name": "parent"},
                       {"id": 2, "name": "child", "p.name": "parent"})
    assert filled.row(sql) == expected
    assert filled.rows(sql) == [expected]


def test_star_and_a_column_of_the_same_name_follow_the_same_rule(filled, place):
    found = filled.row("SELECT c.*, p.name FROM fgt_items c JOIN fgt_items p ON p.id = c.parent_id")
    assert found["name"] == by_kind("child", "parent", "child")
    assert found.get("p.name") == by_kind(None, None, "parent")
    assert len(found) == by_kind(8, 8, 9)
