"""Deadline-bound waiting. Test files use this instead of ``time.sleep``."""
from __future__ import annotations

import time


def until(predicate, timeout: float = 5.0, interval: float = 0.01, message: str | None = None):
    """Poll ``predicate`` until it returns a truthy value and return that value.

    Raises ``AssertionError`` when the deadline passes first.
    """
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(message or f"condition not met within {timeout:g}s")
        time.sleep(interval)


def never(predicate, duration: float = 0.2, interval: float = 0.01, message: str | None = None) -> None:
    """Assert that ``predicate`` stays falsy for ``duration`` seconds."""
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        if predicate():
            raise AssertionError(message or f"condition became true within {duration:g}s")
        time.sleep(interval)
