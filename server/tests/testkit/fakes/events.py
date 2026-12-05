"""Event delivery: a sink that receives what the server publishes.

The sink subscribes real queues through the publisher's own ``subscribe``, so routing by audience
and by project is the product's. Nothing is sent over HTTP.
"""
from __future__ import annotations

import asyncio

import pytest


class EventSink:
    def __init__(self, publisher):
        self._publisher = publisher
        self._queues: list[tuple[str, asyncio.Queue]] = []
        self.received: list = []

    def subscribe(self, user_id: str, project: str | None = None) -> None:
        """Start receiving events addressed to ``user_id`` and broadcasts for ``project``."""
        queue = asyncio.run(self._publisher.subscribe(user_id, project))
        self._queues.append((user_id, queue))

    def drain(self) -> list:
        """Move queued events into ``received`` and return everything received so far."""
        for _user_id, queue in self._queues:
            while True:
                try:
                    self.received.append(queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
        return list(self.received)

    def types(self) -> list[str]:
        return [event.event_type for event in self.drain()]

    def close(self) -> None:
        for user_id, queue in self._queues:
            asyncio.run(self._publisher.unsubscribe(user_id, queue))
        self._queues.clear()


@pytest.fixture
def event_sink(monkeypatch):
    """An ``EventSink`` on the real publisher; call ``subscribe(user_id)`` before acting."""
    from flowgate.infra.events import publisher

    # subscribe() records the running loop; keep that out of the next test.
    monkeypatch.setattr(publisher, "_main_loop", publisher._main_loop)
    sink = EventSink(publisher)
    yield sink
    sink.close()
