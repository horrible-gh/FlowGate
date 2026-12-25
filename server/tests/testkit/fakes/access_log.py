"""Stand-in for the access log tests: the clock the summary of empty Agent claims is timed by."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def claim_clock(monkeypatch):
    """``claim_clock(seconds)`` moves the clock of the claim summary on; it stands still in between."""
    from flowgate.infra import observability

    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(observability, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def skip(seconds: float) -> None:
        clock.now += seconds

    return skip
