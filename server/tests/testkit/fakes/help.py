"""Stand-in for the interaction/help tests: an audit log that cannot be written.

Every authenticated help call records a ``help_viewed`` / ``help_tools_viewed`` event, best effort: a log that is down
must never turn a good help answer into an error. ``break_event_log`` takes the log away from the test's own copy of the
migrated database, after the test has set up what it needs.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def break_event_log(db_path):
    """``break_event_log()`` drops the table the audit events are written to."""
    import sqlite3

    def drop() -> None:
        connection = sqlite3.connect(str(db_path))
        try:
            connection.execute("DROP TABLE IF EXISTS events")
            connection.commit()
        finally:
            connection.close()

    return drop
