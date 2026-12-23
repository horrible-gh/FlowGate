"""Runs the SQL files of the ``auth2fa`` package on the database object of ``sqlalchemy_db``."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import auth2fa

from flowgate.infra.db import dialect
from flowgate.infra.db.sqlalchemy_db import SQLAlchemyDatabase

_SQL_FOLDER = Path(auth2fa.__file__).parent / "sql"
_COMMENT_LINE = re.compile(r"^\s*--.*$", re.MULTILINE)
_NAMED_VALUE = re.compile(r":(\w+)")


class Auth2faAdapter:
    """The object ``TwoFactorAuth(sq=...)`` stores its records through.

    The adapter shipped with ``auth2fa`` takes every database for SQLite when ``sqloader`` is not installed.
    """

    def __init__(self, database: SQLAlchemyDatabase):
        if database.db_type not in (dialect.SQLITE, dialect.MYSQL, dialect.POSTGRESQL):
            raise ValueError(f"unknown database kind: {database.db_type!r}")
        self._database = database

    def execute(self, path: str, /, **values: Any) -> list[dict]:
        """Run ``sql/<path>.sql`` of the package: the rows of a query, an empty list for anything else."""
        text = _COMMENT_LINE.sub("", (_SQL_FOLDER / f"{path}.sql").read_text(encoding="utf-8"))
        rows: list[dict] = []
        for statement in filter(None, map(str.strip, text.split(";"))):
            sql = dialect.translate(_NAMED_VALUE.sub("?", statement), self._database.db_type)
            params = [values[name] for name in _NAMED_VALUE.findall(statement)]
            if statement.upper().startswith("SELECT"):
                rows = list(self._database.fetch_all(sql, params))
            else:
                self._database.execute(sql, params)
        return rows
