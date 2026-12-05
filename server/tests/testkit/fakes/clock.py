"""Clock: a time the test moves by hand instead of sleeping.

The server stamps rows with ``flowgate.infra.db.connection.now_iso``. Modules import that function
by name, so the fake replaces it in ``connection`` and in every loaded ``flowgate`` module that
holds the same function, and puts the original back afterwards.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

import pytest

JST = timezone(timedelta(hours=9))
START = datetime(2026, 1, 5, 9, 0, 0, tzinfo=JST)


class FakeClock:
    def __init__(self, start: datetime = START):
        self._now = start

    def now(self) -> datetime:
        return self._now

    def now_iso(self) -> str:
        return self._now.isoformat(timespec="seconds")

    def set(self, moment: datetime) -> None:
        self._now = moment if moment.tzinfo is not None else moment.replace(tzinfo=JST)

    def advance(self, seconds: float = 0.0, **delta) -> datetime:
        """Move time forward: ``advance(30)``, ``advance(minutes=5)``, ``advance(days=1)``."""
        self._now = self._now + timedelta(seconds=seconds, **delta)
        return self._now


def _flowgate_modules():
    for name, module in list(sys.modules.items()):
        if module is not None and (name == "flowgate" or name.startswith("flowgate.")):
            yield module


def _rebind(old, new) -> None:
    for module in _flowgate_modules():
        for attribute, value in list(vars(module).items()):
            if value is old:
                setattr(module, attribute, new)


@pytest.fixture
def clock():
    """A ``FakeClock`` that drives the server's row timestamps for this test."""
    from flowgate.infra.db import connection

    fake = FakeClock()
    original = connection.now_iso

    def fake_now_iso() -> str:
        return fake.now_iso()

    _rebind(original, fake_now_iso)
    try:
        yield fake
    finally:
        # Also covers modules first imported during the test, which bound the fake by name.
        _rebind(fake_now_iso, original)
