"""A PostgreSQL or MySQL server that exists only as its answers, for the tests of ``testkit.db.ServerDatabase``.

``BusyPostgres(refusals)`` refuses that many ``DROP DATABASE`` because another session is connected.
``MysqlTables(tables, path)`` keeps the ``CREATE TABLE`` text of every table of its databases; ``path`` is the SQLite
file that stands in for the connection of the product's queries. Both list the statements they were sent in ``sent``.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from types import SimpleNamespace

from testkit import db

_QUALIFIED = re.compile(r"`(\w+)`\.`(\w+)`")


class BusyPostgres(db.ServerDatabase):
    def __init__(self, refusals: int):
        super().__init__("postgres", "postgresql://fg:pw@db.example/admin")
        self.refusals = refusals
        self.sent: list[str] = []

    @contextmanager
    def _admin(self, database=None):
        yield SimpleNamespace(execute=self._answer)

    def _answer(self, sql, params=()):
        from psycopg2 import errors

        self.sent.append(sql.split()[0])
        if sql.startswith("DROP DATABASE") and self.refusals:
            self.refusals -= 1
            raise errors.ObjectInUse("database is being accessed by other users")


class MysqlTables(db.ServerDatabase):
    def __init__(self, tables: dict[str, str], path):
        super().__init__("mysql", "mysql://fg:pw@db.example/admin")
        self.databases: dict[str, dict[str, str]] = {}
        self.sent: list[str] = []
        self._installed, self._path = tables, path

    def install(self, database):
        self.databases[database] = dict(self._installed)
        return []

    def open_product_backend(self, database, name=None):
        return db.open_sqlite_backend(self._path, "sqlalchemy")

    @contextmanager
    def _admin(self, database=None):
        rows: list[tuple] = []

        def execute(sql, params=()):
            self.sent.append(sql)
            rows[:] = self._answer(sql, params, database)

        yield SimpleNamespace(execute=execute, fetchone=lambda: rows[0], fetchall=lambda: list(rows))

    def _answer(self, sql, params, current) -> list[tuple]:
        if "information_schema.tables" in sql:
            return [(name,) for name in self.databases[params[0]]]
        named = _QUALIFIED.findall(sql)
        if sql.startswith("SHOW CREATE TABLE"):
            return [(named[0][1], self.databases[named[0][0]][named[0][1]])]
        if sql.startswith("DROP TABLE"):
            del self.databases[named[0][0]][named[0][1]]
        elif sql.startswith("CREATE TABLE"):
            self.databases[current][sql.split("`")[1]] = sql
        for database, table in named if sql.startswith(("TRUNCATE", "INSERT")) else ():
            assert table in self.databases[database], f"{table} is missing in {database}"
        return []
