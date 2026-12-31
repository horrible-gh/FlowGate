"""A stand-in for the moment a plain run cannot produce: something that happens in the middle of a copy.

* ``during_copy``: one call of ``records_migration._copy`` is replaced by an action the test names
  (``action(source, target, copy)``, where ``copy`` is the real function).
"""
from __future__ import annotations

import pytest


@pytest.fixture
def during_copy():
    """``arm(action, at=1)``: the ``at``-th copy of this test runs ``action`` instead."""
    from flowgate.infra.storage import records_migration

    real = records_migration._copy

    def arm(action, *, at: int = 1) -> None:
        calls = []

        def interrupted(source, target):
            calls.append(source)
            if len(calls) == at:
                records_migration._copy = real
                action(source, target, real)
            else:
                real(source, target)

        records_migration._copy = interrupted

    try:
        yield arm
    finally:
        records_migration._copy = real
