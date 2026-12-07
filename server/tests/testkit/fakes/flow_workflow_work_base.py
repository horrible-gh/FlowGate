"""Replacements used by the flow/workflow work base tests: a work base save that fails as a broken repository would."""
import pytest


@pytest.fixture
def failing_work_base_save(monkeypatch):
    """Make the conditional save of a work base change raise a repository error, as a broken database would."""
    from flowgate.infra.git.base import group_work

    def broken(*args, **kwargs):
        raise RuntimeError("database write failed")

    monkeypatch.setattr(group_work, "_save_work_base_ref", broken)
