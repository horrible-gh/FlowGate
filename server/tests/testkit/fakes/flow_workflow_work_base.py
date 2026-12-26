"""Replacements used by the flow/workflow work base tests: a work base save that fails as a broken repository would, and
a clock that stands still between two saves."""
from datetime import datetime

import pytest


@pytest.fixture
def work_base_clock_stands_still(monkeypatch):
    """Every work base save has the same time stamp."""
    from flowgate.infra.git.base import group_work

    class StandingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 5, 9, 0, 0, tzinfo=tz)

    monkeypatch.setattr(group_work, "datetime", StandingClock)


@pytest.fixture
def failing_work_base_save(monkeypatch):
    """Make the conditional save of a work base change raise a repository error, as a broken database would."""
    from flowgate.infra.git.base import group_work

    def broken(*args, **kwargs):
        raise RuntimeError("database write failed")

    monkeypatch.setattr(group_work, "_save_work_base_ref", broken)
