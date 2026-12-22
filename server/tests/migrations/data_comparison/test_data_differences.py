"""What the comparison with a summary finds, and that it names no value."""
import tracemalloc

import pytest

from db_migration.data_check import SHOWN_ROWS, compare, save_summary

MISSING = "table item: 1 rows missing (the summary does not hold their keys)"
CHANGES = {
    "one value": ("UPDATE item SET note = 'zq7 First' WHERE code = 'a'", ["table item, row 'a': note"]),
    "NULL to empty": ("UPDATE item SET note = '' WHERE code = 'b'", ["table item, row 'b': note"]),
    "empty to NULL": ("UPDATE item SET other = NULL WHERE code = 'b'", ["table item, row 'b': other"]),
    "empty to blank": ("UPDATE item SET other = ' ' WHERE code = 'b'", ["table item, row 'b': other"]),
    "zero to NULL": ("UPDATE item SET amount = NULL WHERE code = 'a'", ["table item, row 'a': amount"]),
    "NULL to zero": ("UPDATE item SET amount = 0 WHERE code = 'b'", ["table item, row 'b': amount"]),
    "letter moved to the next column": ("UPDATE item SET note = 'zq7on', other = 'etwo' WHERE code = 'c'",
                                        ["table item, row 'c': note, other"]),
    "values exchanged between columns": ("UPDATE item SET note = other, other = note WHERE code = 'b'",
                                         ["table item, row 'b': note, other"]),
    "values exchanged between rows": (
        "UPDATE item SET amount = CASE code WHEN 'a' THEN 3 ELSE 0 END WHERE code IN ('a', 'c')",
        ["table item, row 'a': amount", "table item, row 'c': amount"]),
    "row removed": ("DELETE FROM item WHERE code = 'c'", [MISSING]),
    "key changed": ("UPDATE item SET code = 'z' WHERE code = 'c'",
                    ["table item, row 'z': only in the database", MISSING]),
    "value in a table without a key": ("UPDATE log SET other = 'zq7 new' WHERE other IS NULL",
                                       ["table log, without a primary key: rows differ in other"]),
    "row removed from a table without a key": ("DELETE FROM log WHERE other IS NULL",
                                               ["table log, without a primary key: 1 rows missing"]),
}


@pytest.mark.parametrize("statement, expected", CHANGES.values(), ids=CHANGES.keys())
def test_change_of_the_rows_is_found(database, summary, differences, statement, expected):
    assert differences() == []

    database.run(statement)

    assert sorted(differences()) == sorted(expected)


def test_one_change_in_a_whole_installation_is_found(latest, folder):
    summary = save_summary(latest.target, folder / "installation.json")
    unchanged = compare(summary, latest.target)
    assert unchanged.differences == () and unchanged.tables > 200 and unchanged.rows > 300

    latest.run("UPDATE roles SET updated_at = 'zq7' WHERE role_id = 'role_admin'")

    assert compare(summary, latest.target).differences == ("table roles, row 'role_admin': updated_at",)


def test_added_row_is_found(database, summary, differences):
    database.add("item", {"code": "new", "note": "zq7"})
    database.add("log", {"line": "zq7 line", "other": "zq7"})

    assert differences() == ["table item, row 'new': only in the database",
                             "table log, without a primary key: 1 rows only in the database"]


def test_order_of_the_rows_does_not_matter(database, summary, differences):
    database.run("DELETE FROM item WHERE code = 'a'", "DELETE FROM log WHERE other IS NULL")
    database.add("item", {"code": "a", "parent_id": 1, "note": "zq7 first", "other": "zq7", "amount": 0})
    database.run("UPDATE log SET other = other")
    database.add("log", {"line": "zq7 last", "other": None})

    assert differences() == []


def run_unchecked(database, table, statement):
    """PostgreSQL lets a row without its parent stay only under a key that was not validated."""
    server = database.kind == "postgres"
    database.run(*[f"ALTER TABLE {table} DROP CONSTRAINT {table}_parent"] * server, statement,
                 *[f"ALTER TABLE {table} ADD CONSTRAINT {table}_parent FOREIGN KEY (parent_id) "
                   "REFERENCES parent (id) NOT VALID"] * server)


def lose_parent(database, code, number, table="item"):
    run_unchecked(database, table, f"UPDATE {table} SET parent_id = {number} WHERE code = '{code}'")


def test_row_that_lost_its_parent_is_found(database, summary, differences):
    lose_parent(database, "a", 7707)

    found = differences()

    assert found == ["table item, row 'a': parent_id",
                     "foreign key item (parent_id) -> parent: row 'a' has no parent"]
    assert "7707" not in "".join(found)


def test_other_rows_without_a_parent_in_the_same_number_are_found(database, folder):
    lose_parent(database, "a", 7707)
    summary = save_summary(database.target, folder / "orphan.json")
    assert compare(summary, database.target).differences == ()

    lose_parent(database, "a", 1)
    lose_parent(database, "c", 7707)

    assert compare(summary, database.target).differences[-2:] == (
        "foreign key item (parent_id) -> parent: row 'c' has no parent",
        "foreign key item (parent_id) -> parent: 1 rows that had no parent are missing or have one")


CHILD = "CREATE TABLE child ({}, CONSTRAINT child_parent FOREIGN KEY (parent_id) REFERENCES parent (id)) {}"
CHILDREN = {
    "without a primary key": (CHILD.format("code TEXT, parent_id INTEGER", ""), "a row"),
    "without row numbers": (CHILD.format("code TEXT PRIMARY KEY, parent_id INTEGER", "WITHOUT ROWID"), "row 'b'"),
    "every name of the row number taken": (
        CHILD.format("code TEXT PRIMARY KEY, parent_id INTEGER, rowid TEXT, _rowid_ TEXT, oid TEXT", ""), "row 'b'"),
}


@pytest.mark.parametrize("form", CHILDREN)
def test_rows_without_a_parent_are_told_apart_in_every_form_of_a_table(database, folder, form):
    if database.kind != "sqlite" and form != "without a primary key":
        pytest.skip("a form of SQLite")
    child, row = CHILDREN[form]
    database.run(child)
    database.add("child", *({"code": code, "parent_id": 1} for code in "abc"))
    lose_parent(database, "a", 7707, "child")
    lose_parent(database, "c", 7707, "child")
    summary = save_summary(database.target, folder / "child.json")
    assert compare(summary, database.target).differences == ()

    lose_parent(database, "a", 1, "child")
    lose_parent(database, "b", 8808, "child")

    found = compare(summary, database.target).differences
    assert found[-2:] == (f"foreign key child (parent_id) -> parent: {row} has no parent",
                          "foreign key child (parent_id) -> parent: 1 rows that had no parent are missing or have one")
    assert "7707" not in "".join(found) and "8808" not in "".join(found)


def test_removed_foreign_key_is_found(database, folder):
    database.run("CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent (id))")
    summary = save_summary(database.target, folder / "child.json")

    database.run("DROP TABLE child", "CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER)")

    assert compare(summary, database.target).differences == ("foreign key child (parent_id) -> parent: missing",)


def test_moved_sequence_is_found(database, summary, differences):
    if database.kind == "sqlite":
        database.run("UPDATE sqlite_sequence SET seq = 7707 WHERE name = 'counter'")
        expected = "sequence counter: another next number"
    else:
        database.run("ALTER SEQUENCE counter_id_seq RESTART WITH 7707")
        expected = "sequence counter_id_seq: another next number"

    assert differences() == [expected]


def test_tables_and_columns_that_differ_are_named(database, summary, differences):
    database.run("DROP TABLE log", "CREATE TABLE extra (id INTEGER)", "ALTER TABLE item DROP COLUMN amount",
                 "ALTER TABLE item ADD COLUMN size INTEGER", "DROP TABLE migrations",
                 "CREATE TABLE migrations (filename TEXT PRIMARY KEY)")

    assert differences() == ["table log: missing", "table extra: only in the database",
                             "table item: column amount is missing", "table item: column size is only in the database",
                             "table migrations: column filename has another type"]


def test_version_table_may_be_added_but_not_lost(database, summary, folder):
    database.run("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")

    found = compare(summary, database.target)

    assert (found.differences, found.allowed) == ((), ("alembic_version",))
    managed = save_summary(database.target, folder / "managed.json")
    assert compare(managed, database.target).allowed == ()
    database.run("DROP TABLE alembic_version")
    assert compare(managed, database.target).differences == ("table alembic_version: missing",)


def test_long_list_of_rows_is_cut(database, folder):
    database.add("item", *({"code": f"n{number}", "amount": number} for number in range(100, 130)))
    summary = save_summary(database.target, folder / "many.json")

    database.run("UPDATE item SET amount = amount + 1 WHERE amount >= 100")

    found = compare(summary, database.target).differences
    assert len(found) == SHOWN_ROWS + 1
    assert found[-1] == f"table item: {30 - SHOWN_ROWS} more rows differ"


def test_large_table_is_not_held_in_memory(empty, folder):
    empty.run("CREATE TABLE large (id INTEGER PRIMARY KEY, body TEXT)")
    for start in range(0, 20_000, 1_000):
        empty.add("large", *({"id": number, "body": f"zq7 {number} " * 200} for number in range(start, start + 1_000)))
    tracemalloc.start()
    try:
        summary = save_summary(empty.target, folder / "large.json")
        empty.run("UPDATE large SET body = 'zq7' WHERE id = 12345")
        found = compare(summary, empty.target).differences
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert found == ("table large, row {}: body".format("12345" if empty.kind == "sqlite" else "'12345'"),)
    assert peak < 8_000_000   # the texts alone are more than 40 million characters


def test_many_rows_without_a_parent_are_not_held_in_memory(empty, folder):
    empty.run("CREATE TABLE parent (id INTEGER PRIMARY KEY)",
              CHILD.format("code TEXT PRIMARY KEY, parent_id INTEGER", ""))
    empty.add("parent", {"id": 1})
    codes = [f"{number:0200}" for number in range(20_000)]
    empty.add("child", *({"code": code, "parent_id": 1} for code in codes))
    run_unchecked(empty, "child", f"UPDATE child SET parent_id = 7707 WHERE code <> '{codes[0]}'")
    tracemalloc.start()
    try:
        summary = save_summary(empty.target, folder / "orphans.json")
        unchanged = compare(summary, empty.target).differences
        run_unchecked(empty, "child", "UPDATE child SET parent_id = CASE parent_id WHEN 1 THEN 7707 ELSE 1 END "
                                      f"WHERE code IN ('{codes[0]}', '{codes[1]}')")
        found = compare(summary, empty.target).differences
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert unchanged == ()
    assert sorted(found) == [
        "foreign key child (parent_id) -> parent: 1 rows that had no parent are missing or have one",
        f"foreign key child (parent_id) -> parent: row '{codes[0]}' has no parent",
        f"table child, row '{codes[0]}': parent_id", f"table child, row '{codes[1]}': parent_id"]
    assert peak < 4_000_000   # the primary keys alone are 4 million characters
    assert max(map(len, summary.read_text(encoding="utf-8").splitlines())) < 20_000
