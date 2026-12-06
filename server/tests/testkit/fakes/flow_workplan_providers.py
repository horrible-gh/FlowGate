"""Fake of the flow/workplan tests: the effective AI providers of a project.

The settings service only lists providers a project can run (``cli`` or ``api``, each capable of writing source and running
tests), so a provider that cannot take a code-changing step has no real counterpart. ``effective_providers`` is the boundary
for it: the test appends rows and ``resolve_effective`` answers with exactly those.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def effective_providers(monkeypatch):
    """A list of provider rows (``id``, ``name``, ``exec_type``, ``enabled``) that the AI settings of any project answer with."""
    from flowgate.account.settings.ai import service

    rows: list[dict] = []
    monkeypatch.setattr(service, "resolve_effective", lambda project_id, user_id=None: {"providers": list(rows)})
    return rows
