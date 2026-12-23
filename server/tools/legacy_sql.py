"""Applies the migration files of the previous method to an empty database.

For ``build_db_baseline.py`` and the tests, without ``sqloader``. The server never calls it, and an application that
stopped halfway is not continued.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

MIGRATIONS = Path(__file__).resolve().parents[1] / "sql" / "migrations"
# As sqloader's migrator creates it.
_LEDGER = "CREATE TABLE migrations (filename {} PRIMARY KEY, applied_at {} DEFAULT CURRENT_TIMESTAMP)"
_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)


class LegacySqlError(RuntimeError):
    """A migration file could not be applied."""


def migration_files(kind: str) -> list[Path]:
    return sorted((MIGRATIONS / kind).glob("*.sql"), key=lambda path: path.name)


def apply_to_sqlite(path: "str | Path") -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(_LEDGER.format("TEXT", "DATETIME"))
    for file in migration_files("sqlite"):
        # A new connection for each: some files leave a PRAGMA changed.
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("PRAGMA synchronous = OFF")
            try:
                connection.executescript(file.read_text(encoding="utf-8"))
            except sqlite3.Error as error:
                raise LegacySqlError(f"{file.name}: {error}") from error
            connection.execute("INSERT INTO migrations (filename) VALUES (?)", (file.name,))
            connection.commit()


def apply_to_postgres(connection: Any) -> None:
    """``connection`` is a psycopg2 connection in autocommit mode."""
    import psycopg2

    with connection.cursor() as cursor:
        cursor.execute(_LEDGER.format("VARCHAR(255)", "TIMESTAMP"))
        for file in migration_files("postgres"):
            text = file.read_text(encoding="utf-8")
            if _COMMENT.sub("", text).strip():   # the driver refuses a text without a statement
                try:
                    cursor.execute(text)
                except psycopg2.Error as error:
                    raise LegacySqlError(f"{file.name}: {error}") from error
            cursor.execute("INSERT INTO migrations (filename) VALUES (%s)", (file.name,))
