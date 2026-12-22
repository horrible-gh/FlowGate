"""The installed tables whose constraints the earlier MariaDB files changed: what they accept and refuse."""
import json
from pathlib import Path

import pytest
from sqlalchemy import column, delete, func, insert, select, table

TABLES = json.loads((Path(__file__).parent / "table_rows.json").read_text(encoding="utf-8"))
ROWS, CHANGED = TABLES["rows"], TABLES["changed"]
# The parents of the tables that are here only as parents.
PARENTS = {"groups": ["projects"], "documents": ["projects"], "test_scenarios": ["documents"],
           "graph_drafts": ["groups"], "graph_revisions": ["groups"]}
# Another CHECK of the same table ties these values to a second column.
TIED = {
    ("graph_node_role_slots", "pending_fill"): {"set_by": None},
    ("graph_draft_nodes", "document"): {"doc_type": "R"},
    ("graph_revision_nodes", "document"): {"doc_type": "R"},
}

changed_tables = pytest.mark.parametrize("name", sorted(CHANGED))


def parents_of(name) -> set:
    direct = {key["parent"] for key in CHANGED[name]["foreign_keys"]} if name in CHANGED else set(PARENTS.get(name, ()))
    return direct.union(*map(parents_of, direct))


def add(name, row):
    return insert(table(name, *map(column, row))).values(row)


def where(statement, row):
    for name, value in row.items():
        statement = statement.where(column(name) == value)
    return statement


@pytest.fixture
def prepared(connection, attempt):
    """Writes both rows of every table that ``name`` refers to."""
    def prepare(name):
        needed = parents_of(name)
        for parent, rows in ROWS.items():
            if parent in needed:
                assert [attempt(connection, add(parent, row), keep=True) for row in rows] == ["accepted"] * 2, parent
        return ROWS[name]

    return prepare


@changed_tables
def test_values_of_the_changed_check(connection, attempt, prepared, read_inputs, name):
    first, _second = prepared(name)
    check = CHANGED[name]["check"]
    given = read_inputs("check_inputs")[f"{name}.{check}"]
    (changed,) = given["columns"]
    for value, in given["accepted"]:
        got = attempt(connection, add(name, {**first, changed: value, **TIED.get((name, value), {})}))
        assert got == ("not null" if value is None else "accepted"), value
    for value, in given["refused"]:
        assert attempt(connection, add(name, {**first, changed: value})) == f"check {check}", value


@changed_tables
def test_required_columns_and_defaults(connection, attempt, prepared, name):
    first, _second = prepared(name)
    required, defaults = CHANGED[name]["not_null"], CHANGED[name]["defaults"]
    for part in required:
        assert attempt(connection, add(name, {**first, part: None})) == "not null", part
        if part not in defaults:
            omitted = {key: value for key, value in first.items() if key != part}
            assert attempt(connection, add(name, omitted)) == "not null", part

    assert not set(defaults) & set(first)
    assert attempt(connection, add(name, first), keep=True) == "accepted"
    if defaults:
        stored = connection.execute(select(*map(column, defaults)).select_from(table(name))).one()
        assert dict(stored._mapping) == defaults


@changed_tables
def test_unique_values(connection, attempt, prepared, name):
    first, second = prepared(name)
    assert attempt(connection, add(name, first), keep=True) == "accepted"
    assert attempt(connection, add(name, second)) == "accepted"
    for key in CHANGED[name]["unique"]:
        same = {**second, **{part: first[part] for part in key}}
        assert attempt(connection, add(name, same)) == "unique", key


FOREIGN_KEYS = [(name, key) for name in sorted(CHANGED) for key in CHANGED[name]["foreign_keys"]]


@pytest.mark.parametrize("name, key", FOREIGN_KEYS,
                         ids=lambda value: value if isinstance(value, str) else "-".join(value["columns"]))
def test_parent_is_required_and_its_deletion_does_what_the_key_says(connection, attempt, prepared, name, key):
    first, _second = prepared(name)
    parent = {part: ROWS[key["parent"]][1][part] for part in key["parent_columns"]}
    child = dict(zip(key["columns"], parent.values()))
    absent = {part: 99 if isinstance(value, int) else "absent" for part, value in child.items()}
    assert attempt(connection, add(name, {**first, **absent})) == "foreign key"
    assert attempt(connection, add(name, {**first, **child}), keep=True) == "accepted"

    got = attempt(connection, where(delete(table(key["parent"])), parent), keep=True)

    left = connection.execute(select(func.count()).select_from(table(name))).scalar_one()
    if key["on_delete"] in ("RESTRICT", "NO ACTION"):
        assert (got, left) == ("foreign key", 1)
    elif key["on_delete"] == "CASCADE":
        assert (got, left) == ("accepted", 0)
    else:
        stored = connection.execute(select(*map(column, child)).select_from(table(name))).one()
        assert (got, left, set(stored)) == ("accepted", 1, {None})
