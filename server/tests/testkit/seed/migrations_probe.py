"""Row probes for the schema checks: write one row and report whether the database refused it.

A row counts as refused only when a CHECK, NOT NULL or column-length rule refused it. A row refused for
another reason (a missing parent, a duplicate key) is a broken probe: it raises instead of passing as a
refusal. A value longer than a fixed-width column is refused by the length limit on PostgreSQL (VARCHAR(64))
and MySQL (CHAR(64)) before any CHECK runs; SQLite has no such limit, so its CHECK refuses it instead.
"""
from __future__ import annotations

from contextlib import contextmanager

from testkit.seed.migrations import open_scratch

_CHECK_MARKERS = ("check constraint", "not null constraint", "not-null constraint", "null value in column",
                  "cannot be null")
# a value wider than the column: PostgreSQL "value too long for type character varying(64)",
# MySQL "Data too long for column 'unit_key_hash' at row 1"
_LENGTH_MARKERS = ("value too long for type", "data too long for column")


def insert_row(scratch, table: str, row: dict) -> None:
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    scratch.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(row.values()))


def delete_row(scratch, table: str, row: dict, keys) -> None:
    where = " AND ".join(f"{key} = ?" for key in keys)
    scratch.execute(f"DELETE FROM {table} WHERE {where}", [row[key] for key in keys])


def count_rows(scratch, table: str, **where) -> int:
    clause = " AND ".join(f"{column} = ?" for column in where) or "1 = 1"
    return scratch.query(f"SELECT COUNT(*) AS n FROM {table} WHERE {clause}", list(where.values()))[0]["n"]


def is_refused(scratch, table: str, row: dict, keys) -> bool:
    """True when a CHECK / NOT NULL rule refuses ``row``; an accepted row is removed again by ``keys``."""
    try:
        insert_row(scratch, table, row)
    except scratch.rejection as exc:
        if not any(marker in str(exc).lower() for marker in _CHECK_MARKERS + _LENGTH_MARKERS):
            raise AssertionError(f"{table} refused the row for another reason: {exc}") from exc
        return True
    delete_row(scratch, table, row, keys)
    return False


@contextmanager
def latest_scratch(kind: str, workdir, template):
    """A scratch database of ``kind`` with every migration applied (SQLite: a copy of the ``template`` file)."""
    if kind == "sqlite":
        with open_scratch("sqlite", workdir, template=template) as scratch:
            yield scratch
        return
    with open_scratch(kind, workdir) as scratch:
        scratch.migrate()
        yield scratch
