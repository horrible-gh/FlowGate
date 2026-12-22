"""A new installation: what the migration files of the previous method leave in an empty database.

The SQL is in ``baseline/<kind>/`` and comes from ``tools/build_db_baseline.py``.
"""
from __future__ import annotations

import re
from pathlib import Path

from alembic import op

from db_migration.errors import MigrationError
from db_migration.statements import run_statements
from db_migration.target import MYSQL, POSTGRES, SQLITE

revision = "baseline"
down_revision = None
rollback = "restore"

# The body of a SQLite trigger holds semicolons, so a line of its own separates the statements.
SEPARATOR = "\n--;;\n"
FILES = ("schema.sql", "data.sql")
FOLDER = Path(__file__).resolve().parents[1] / "baseline"
_KINDS = {"sqlite": SQLITE, "mysql": MYSQL, "mariadb": MYSQL, "postgresql": POSTGRES}
_CREATED = re.compile(r'(CREATE (?:TABLE|VIEW|SEQUENCE)|INSERT INTO) ["`]?(?!sqlite_)(\w+)', re.I)


def statements(kind: str) -> list[str]:
    """The structure, then the rows, for ``sqlite``, ``mysql`` or ``postgres``."""
    found: list[str] = []
    for name in FILES:
        path = FOLDER / kind / name
        if not path.is_file():
            raise MigrationError(f"There is no SQL yet to install on {kind}: {path} is missing")
        found += path.read_text(encoding="utf-8").strip("\n").split(SEPARATOR)
    return found


def created_objects(kind: str) -> dict[str, int]:
    """Every table, view and sequence and how many rows it gets; one INSERT is one row."""
    counts: dict[str, int] = {}
    for statement in statements(kind):
        if match := _CREATED.match(statement):
            counts[match[2]] = counts.get(match[2], 0) + (match[1].upper() == "INSERT INTO")
    return counts


def upgrade() -> None:
    connection = op.get_bind()
    sql = statements(_KINDS[connection.dialect.name])
    # An installation of the previous method that stopped before its first file left this table without rows.
    run_statements(connection, ["DROP TABLE IF EXISTS migrations", *sql])
