"""Rows of a SQLite database whose foreign key leads nowhere, told apart by what they say and not by where they are."""
from __future__ import annotations

import sqlite3
from collections import Counter
from typing import Any, Iterator, NamedTuple, Sequence

from db_migration.errors import MigrationError, NewForeignKeyViolations

_SHOWN = 10


class Violation(NamedTuple):
    table: str
    key: "tuple | None"        # the primary key values; None when the table has no primary key
    columns: tuple[str, ...]
    values: tuple
    parent: str

    def describe(self) -> str:
        """Without the foreign key values."""
        row = "a row" if self.key is None else f"row {', '.join(map(repr, self.key))}"
        return f"{self.table} {row}: {', '.join(self.columns)} -> {self.parent}"


def foreign_key_violations(connection: sqlite3.Connection) -> "Counter[Violation]":
    """Every violation with how often it occurs (more than once only without a primary key).

    ``foreign_key_check`` names rows and keys by internal numbers, which change when a table is rebuilt.
    Raises ``MigrationError`` when the rows found again are not as many as it reported.
    """
    broken: dict[tuple[str, int], list] = {}
    for table, row_id, _parent, number in connection.execute("PRAGMA main.foreign_key_check"):
        broken.setdefault((table, number), []).append(row_id)
    found: Counter[Violation] = Counter()
    for (table, number), row_ids in broken.items():
        parent, pairs = _foreign_key(connection, table, number)
        columns = [column for column, _referenced in pairs]
        key = _primary_key(connection, table)
        wanted = ", ".join(f"c.{_quoted(name)}" for name in [*key, *columns])
        rows = list(_rows(connection, table, wanted, row_ids, parent, pairs))
        if len(rows) != len(row_ids):
            raise MigrationError(f"{table}: SQLite reports {len(row_ids)} rows without their {parent}, "
                                 f"but {len(rows)} were found")
        for row in rows:
            found[Violation(table.lower(), tuple(row[:len(key)]) if key else None,
                            tuple(name.lower() for name in columns), tuple(row[len(key):]), parent.lower())] += 1
    return found


def _rows(connection: sqlite3.Connection, table: str, wanted: str, row_ids: list, parent: str,
          pairs: Sequence[tuple]) -> Iterator[Any]:
    source = f"SELECT {wanted} FROM main.{_quoted(table)} AS c WHERE "
    row_number = _row_number_name(connection, table)
    if row_ids[0] is not None and row_number:
        for row_id in row_ids:
            yield from connection.execute(f"{source}c.{row_number} = ?", (row_id,))
        return
    # A WITHOUT ROWID table, or one whose columns hide the row number: the rows are looked up by the key's definition.
    condition = " AND ".join(f"c.{_quoted(column)} IS NOT NULL" for column, _referenced in pairs)
    parent_key = _primary_key(connection, parent)
    if _columns(connection, parent):
        # As for the foreign key itself, the parent's column alone decides: standing left, by its collation, and
        # by its type, because the plus takes the type of the child's column out of the comparison.
        match = " AND ".join(f"p.{_quoted(referenced or parent_key[position])} = +c.{_quoted(column)}"
                             for position, (column, referenced) in enumerate(pairs))
        condition += f" AND NOT EXISTS (SELECT 1 FROM main.{_quoted(parent)} AS p WHERE {match})"
    yield from connection.execute(source + condition)


def _row_number_name(connection: sqlite3.Connection, table: str) -> "str | None":
    """The name of the internal row number that no column of the table has taken."""
    # table_xinfo also lists generated columns.
    taken = {row[1].lower() for row in connection.execute(f"PRAGMA main.table_xinfo({_quoted(table)})")}
    return next((name for name in ("rowid", "_rowid_", "oid") if name not in taken), None)


def _foreign_key(connection: sqlite3.Connection, table: str, number: int) -> tuple[str, list[tuple]]:
    """The parent table and ``(column, referenced column)`` pairs; the second is None for the parent's primary key."""
    rows = sorted((row for row in connection.execute(f"PRAGMA main.foreign_key_list({_quoted(table)})")
                   if row[0] == number), key=lambda row: row[1])
    return rows[0][2], [(row[3], row[4]) for row in rows]


def _columns(connection: sqlite3.Connection, table: str) -> list:
    return connection.execute(f"PRAGMA main.table_info({_quoted(table)})").fetchall()


def _primary_key(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in sorted(_columns(connection, table), key=lambda row: row[5]) if row[5]]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class ViolationGuard:
    """Refuses the revision that adds a violation; the ones a database already had may stay."""

    def __init__(self, connection: sqlite3.Connection):
        self._known = foreign_key_violations(connection)

    def check(self, *, ctx: Any, **_details: Any) -> None:
        """An ``on_version_apply`` callback: it runs before the commit, and raising undoes the revision."""
        found = foreign_key_violations(ctx.connection.connection.driver_connection)
        new = found - self._known
        if new:
            shown = "; ".join(violation.describe() for violation in list(new)[:_SHOWN])
            raise NewForeignKeyViolations(f"{sum(new.values())} new foreign key violations: {shown}", new)
        self._known = found
