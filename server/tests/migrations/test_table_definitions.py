"""The columns of ``flowgate.infra.db.tables`` are exactly those of a new installation."""
from sqlalchemy import TableClause

from flowgate.infra.db import tables


def defined() -> dict:
    return {name: value for name, value in vars(tables).items() if isinstance(value, TableClause)}


def test_variable_has_the_name_of_its_table_and_a_column_is_listed_once():
    assert defined()
    for name, table in defined().items():
        columns = [column.name for column in table.columns]
        assert (table.name, len(columns)) == (name, len(set(columns)))


def test_columns_are_those_of_a_new_installation(latest_database):
    installed = latest_database.schema()["tables"]
    if latest_database.kind == "mysql":
        # MariaDB emulates partial unique indexes with invisible generated columns; they are not data.
        for row in latest_database.query("SELECT table_name AS t, column_name AS c, extra AS e "
                                         "FROM information_schema.columns WHERE table_schema = DATABASE()"):
            if "GENERATED" in row["e"] and "INVISIBLE" in row["e"]:
                installed[row["t"].lower()].remove(row["c"].lower())

    assert {name: {column.name for column in table.columns} for name, table in defined().items()} == {
        name: installed.get(name) for name in defined()}
