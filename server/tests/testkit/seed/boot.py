"""Rows and payloads of the boot tests: browser reports read back from the server log table.

``POST /client-reports/tree-read-failed`` only writes to ``server_logs``; there is no route that lists
them, so ``browser_report_rows`` reads the table the route wrote to.
"""
from __future__ import annotations


def tree_read_failure(**overrides) -> dict:
    """A valid tree read failure report; ``overrides`` replace fields (a key set to ``None`` is dropped)."""
    body = {"id": "tree-12345678", "project_id": "project-one", "screen": "full_tree", "status": 504,
            "elapsed_ms": 10, "occurred_at": "2026-11-19T00:00:00Z", "request_id": "request-123"}
    body.update(overrides)
    return {key: value for key, value in body.items() if value is not None}


def browser_report_rows() -> list[dict]:
    """Rows the browser reports left in the server log table, oldest first."""
    from flowgate.infra.db.connection import get_store

    return get_store()._fetch_all("SELECT * FROM server_logs WHERE source = ? ORDER BY id", ["browser"])
