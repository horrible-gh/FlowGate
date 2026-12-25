"""Scripted readings of the API tool loop's time left, for a deadline that falls between two of them.

    time_readings(1000.0, 0.0)   # the next readings in order; the last one repeats

The loop reads its time twice per turn: at the start of the turn and right before the model call.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def time_readings(api_loop, monkeypatch):
    from flowgate.ai.invoke.engine import runtime

    def script(*readings: float) -> None:
        queue = list(readings)
        monkeypatch.setattr(runtime._svc(), "_remaining_sec",
                            lambda run: queue.pop(0) if len(queue) > 1 else queue[0])

    return script
