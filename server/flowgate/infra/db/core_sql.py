"""Turns a SQLAlchemy Core statement into the SQL text and the values ``FlowGateStore`` sends to the driver.

The text is finished for one database: the driver's own placeholders, one placeholder per value of an ``IN``
list and a literal ``%`` doubled where the driver formats the text. ``dialect.translate`` must not see it again.
"""
from __future__ import annotations

from sqlalchemy import Executable
from sqlalchemy.dialects.mysql import pymysql
from sqlalchemy.dialects.postgresql import psycopg2
from sqlalchemy.dialects.sqlite import pysqlite

from flowgate.infra.db.dialect import MYSQL, POSTGRESQL, SQLITE

# The drivers are named: SQLAlchemy's default for PostgreSQL is psycopg 3, which puts casts into the text.
_DIALECTS = {
    SQLITE: pysqlite.dialect(paramstyle="qmark"),
    MYSQL: pymysql.dialect(paramstyle="format"),
    POSTGRESQL: psycopg2.dialect(paramstyle="format"),
}


def finished_sql(statement: Executable, db_type: int) -> tuple[str, list]:
    """``(text, values)`` of ``statement`` for the database kind ``db_type`` (a code of ``dialect``)."""
    if not isinstance(statement, Executable):
        raise TypeError(f"expected SQL text or a SQLAlchemy statement, not {type(statement).__name__}")
    state = statement.compile(dialect=_DIALECTS[db_type]).construct_expanded_state()
    return state.statement, list(state.positional_parameters)
