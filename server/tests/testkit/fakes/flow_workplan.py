"""Fakes of the flow/workplan tests: started cards of a plan and the effective AI providers of a project.

The card start port (``flow/workplan/plan/card_starts``) asks the Graph which deployed cards already ran. The fake answers
``True`` for the card ids in the set a test gives it and ``False`` for the others; the handler that was registered comes back
afterwards.

The settings service only lists providers a project can run (``cli`` or ``api``, each capable of writing source and running
tests), so a provider that cannot take a code-changing step has no real counterpart. ``effective_providers`` is the boundary
for it: the test appends rows and ``resolve_effective`` answers with exactly those.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def started_cards():
    """A set of card ids; each one in it counts as a card that already ran, for the plan routes of this test."""
    from flowgate.flow.workplan.plan import card_starts

    started: set[str] = set()

    def handler(doc: dict) -> dict:
        return {card_id: card_id in started for card_id in started}

    previous = card_starts._handler
    card_starts.register(handler)
    try:
        yield started
    finally:
        card_starts.register(previous) if previous is not None else card_starts.unregister()


def _restore_card_starts(previous) -> None:
    from flowgate.flow.workplan.plan import card_starts

    card_starts.register(previous) if previous is not None else card_starts.unregister()


@pytest.fixture
def unjudged_cards():
    """A set of card ids; each one in it is a deployed card whose run facts cannot be read (the port answers ``None``)."""
    from flowgate.flow.workplan.plan import card_starts

    unjudged: set[str] = set()
    previous = card_starts._handler
    card_starts.register(lambda doc: {card_id: None for card_id in unjudged})
    try:
        yield unjudged
    finally:
        _restore_card_starts(previous)


@pytest.fixture
def unreadable_card_starts():
    """The card start port fails whenever the plan routes ask it (the Graph cannot be read)."""
    from flowgate.flow.workplan.plan import card_starts

    def handler(doc: dict) -> dict:
        raise RuntimeError("run facts cannot be read")

    previous = card_starts._handler
    card_starts.register(handler)
    try:
        yield
    finally:
        _restore_card_starts(previous)


@pytest.fixture
def effective_providers(monkeypatch):
    """A list of provider rows (``id``, ``name``, ``exec_type``, ``enabled``) that the AI settings of any project answer with."""
    from flowgate.account.settings.ai import service

    rows: list[dict] = []
    monkeypatch.setattr(service, "resolve_effective", lambda project_id, user_id=None: {"providers": list(rows)})
    return rows
