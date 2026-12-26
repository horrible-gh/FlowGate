"""Stand-in for the run detail tests: one run whose detail cannot be read."""
from __future__ import annotations

import pytest


@pytest.fixture
def failing_run_detail(monkeypatch):
    """``failing_run_detail(run_id, error)``: reading that run's detail raises ``error``; other runs are read as usual."""
    from flowgate.ai.invoke import service

    read = service.get_run_detail

    def fail(run_id: str, error: Exception) -> None:
        def get_run_detail(asked, *args, **kwargs):
            if asked == run_id:
                raise error
            return read(asked, *args, **kwargs)

        monkeypatch.setattr(service, "get_run_detail", get_run_detail)

    return fail
