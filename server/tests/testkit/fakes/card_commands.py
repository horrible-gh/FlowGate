"""Stand-ins for the card_commands tests: a database without the command tables and a command that loses its owner.

The missing-tables fixture leaves the test's own copy of the migrated database as a
server that has not applied migration 216 leaves it.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def no_command_tables(db_path):
    """The command card tables (migration 216) are missing. Prepared with the database, before any server code runs."""
    import sqlite3

    connection = sqlite3.connect(str(db_path))
    try:
        for name in ("graph_node_command_runs", "graph_node_commands"):
            connection.execute(f"DROP TABLE IF EXISTS {name}")
        connection.commit()
    finally:
        connection.close()


@pytest.fixture
def lost_process_owner():
    """A command whose process has started loses its owner: waiting for it fails the way a server that lost the
    bookkeeping of its own process tree does (``OwnershipError``), and the tree is proved empty at once (the command
    really ended, as the server's own check would find it). The processes themselves are real."""
    from flowgate.delivery.report.self_check import executor
    from flowgate.infra.process import command_queue

    wait, settle = executor.wait, command_queue._settle_tree

    def lost(*args, **kwargs):
        raise executor.OwnershipError("selfcheck_process_owner_unavailable")

    executor.wait, command_queue._settle_tree = lost, lambda record: True
    try:
        yield
    finally:
        executor.wait, command_queue._settle_tree = wait, settle
