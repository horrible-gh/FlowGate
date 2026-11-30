"""Internal timings and batch sizes are fixed in code.

Lock heartbeats, leases, sweep batches and the like used to be read from ``FLOWGATE_*``
environment variables. They depend on one another (a heartbeat TTL of at least three
intervals, a lease renewed within a third of the lease, ...), so one changed alone breaks
locking or liveness; they are not an operator's to set and a deployment's environment no
longer reaches them. Values an operator does set are on the System screens
(``flowgate.account.settings.system.runtime_values``).

A test run (``TESTING=1``) may still shorten one through its old variable name.
"""
from __future__ import annotations

import os


def override(name: str) -> str | None:
    """The test-run override for ``name``, else None (= use the value written in the code)."""
    if os.environ.get("TESTING") != "1":
        return None
    return os.environ.get(name)
