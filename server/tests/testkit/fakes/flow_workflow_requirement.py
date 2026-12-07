"""The requirement start card a Flow create places (``POST /api/v1/groups`` with ``with_requirement``), made to fail.

``failing_requirement_card.refuse(status, code)`` makes the card's guarded draft save refuse with that Graph error;
``failing_requirement_card.crash()`` makes the card placement raise an unexpected error. Either way
``failing_requirement_card.flow_ids`` lists the Flows the create tried to place the card on.
"""
from __future__ import annotations

import pytest


class FailingRequirementCard:
    def __init__(self, monkeypatch):
        from flowgate.interaction.chat.control import requirement

        self._monkeypatch, self._requirement = monkeypatch, requirement
        self.flow_ids: list[str] = []
        real = requirement.place

        def place(group, *args, **kwargs):
            self.flow_ids.append(group["group_id"])
            return real(group, *args, **kwargs)

        monkeypatch.setattr(requirement, "place", place)

    def refuse(self, status: int = 409, code: str = "draft_conflict") -> None:
        from flowgate.flow.graph.engine import graph_service
        from flowgate.flow.graph.engine.errors import GraphApiError

        def write_draft(*_args, **_kwargs):
            raise GraphApiError(status, code, {"why": "test"})

        self._monkeypatch.setattr(graph_service, "write_draft", write_draft)

    def crash(self, error: Exception | None = None) -> None:
        def place(group, *_args, **_kwargs):
            self.flow_ids.append(group["group_id"])
            raise error or RuntimeError("storage down")

        self._monkeypatch.setattr(self._requirement, "place", place)


@pytest.fixture
def failing_requirement_card(monkeypatch):
    return FailingRequirementCard(monkeypatch)
