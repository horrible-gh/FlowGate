"""How a revision runs its SQL."""
from __future__ import annotations

from typing import Iterable

from sqlalchemy.engine import Connection


def run_statements(connection: Connection, statements: Iterable[str]) -> None:
    """Send each statement to the driver as it is written: ``:name`` and ``%`` mean nothing here.

    ``connection`` is ``op.get_bind()``; one item is one statement.
    """
    if isinstance(statements, str):
        raise TypeError("statements must be a list of statements, not one string")
    for statement in statements:
        connection.exec_driver_sql(statement, execution_options={"no_parameters": True}).close()
