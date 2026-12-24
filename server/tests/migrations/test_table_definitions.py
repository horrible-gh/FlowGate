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

    assert {name: {column.name for column in table.columns} for name, table in defined().items()} == {
        name: installed.get(name) for name in defined()}
