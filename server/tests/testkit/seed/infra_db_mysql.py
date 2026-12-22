"""One table for the MySQL / MariaDB test of the SQLAlchemy database object, and plain statements on it.

The table is made in the database ``FLOWGATE_MYSQL_TEST_DSN`` names, under a name of its own, and dropped at the end
of the test. No database is created and no other table is read or written. The statements live here because test
files may not contain row writes.
"""
from __future__ import annotations

import os
import uuid
from contextlib import contextmanager

from testkit import db as testdb


def open_database():
    """The product's SQLAlchemy database object on the database of the address."""
    from flowgate.infra.db.sqlalchemy_db import create_database

    name = testdb.DB_DSN_ENV["mysql"]
    raw = os.environ.get(name)
    if not raw:
        raise AssertionError(f"{testdb.DB_KIND_ENV}=mysql needs {name}")
    return create_database("mysql", acquire_timeout=30.0, **testdb.parse_dsn("mysql", raw))


class Rows:
    """The statements on this test's table; ``on`` is the database object or an open transaction of it."""

    def __init__(self, database):
        self.database = database
        self.table = f"fgt_{uuid.uuid4().hex}"
        self.insert = f"INSERT INTO {self.table} (id, name, parent_id) VALUES (%s, %s, %s)"

    def create(self) -> None:
        self.database.execute(f"CREATE TABLE {self.table} (id INTEGER PRIMARY KEY, name VARCHAR(50) NOT NULL UNIQUE, "
                              "parent_id INTEGER NULL) ENGINE=InnoDB")

    def drop(self) -> None:
        self.database.execute(f"DROP TABLE IF EXISTS {self.table}")

    def add(self, on, row_id: int, name: str, parent_id: "int | None" = None) -> None:
        on.execute(self.insert, [row_id, name, parent_id])

    def rename(self, on, name: str, row_id: int) -> int:
        """Set the name of the row inside a transaction; returns the row count of the driver."""
        return on.execute(f"UPDATE {self.table} SET name = %s WHERE id = %s", [name, row_id]).rowcount

    def names(self, on=None) -> list[str]:
        sql = f"SELECT name FROM {self.table} ORDER BY id"
        if on is None:
            return [row["name"] for row in self.database.fetch_all(sql)]
        on.execute(sql)
        return [row["name"] for row in on.fetchall()]


@contextmanager
def own_table(database):
    """A table this call created; when CREATE is refused the name may be another's, so nothing is dropped."""
    rows = Rows(database)
    rows.create()
    try:
        yield rows
    finally:
        rows.drop()


@contextmanager
def scratch_rows():
    database = open_database()
    try:
        with own_table(database) as rows:
            yield rows
    finally:
        database.close()
