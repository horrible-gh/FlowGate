"""SSE stream tests: a short heartbeat, a switchable authentication lookup and live connections.

The stream route answers one request for as long as the stream lives. ``SseConnection`` runs that
request in a thread, so a test can publish events and revoke the login while the stream is open,
then end it (``SseServer.stop``) and read what the browser would have received.
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

STREAM = "/api/v1/events/stream"
HEARTBEAT_SECONDS = 0.02


def parse_frames(text: str) -> list[dict]:
    """The frames of an SSE body: ``{"id", "event", "data"}`` with ``data`` decoded from JSON."""
    frames = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        frame = {}
        for line in block.split("\n"):
            name, _, value = line.partition(": ")
            frame[name] = value
        frame["data"] = json.loads(frame["data"])
        frames.append(frame)
    return frames


class SseConnection:
    """One stream request running in its own thread; ``finish`` waits for the stream to end."""

    def __init__(self, client, params=None, headers=None):
        self._client, self._params, self._headers = client, params, headers
        self.response = None
        self._error = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self.response = self._client.get(STREAM, params=self._params, headers=self._headers)
        except BaseException as error:  # reported by finish()
            self._error = error

    def join(self, timeout: float = 20.0) -> None:
        self._thread.join(timeout)

    def finish(self, timeout: float = 20.0):
        """The finished response; fails when the stream is still open after ``timeout`` seconds."""
        self.join(timeout)
        if self._thread.is_alive():
            raise AssertionError("the stream did not end")
        if self._error is not None:
            raise self._error
        return self.response

    def frames(self, *, ignore_ping: bool = True) -> list[dict]:
        frames = parse_frames(self.finish().text)
        return [frame for frame in frames if not (ignore_ping and frame["event"] == "ping")]


class SseServer:
    def __init__(self, app, publisher):
        self._app, self._publisher = app, publisher
        self._connections: list[SseConnection] = []
        self._install_shutdown_event()

    def _install_shutdown_event(self):
        self._shutdown = asyncio.Event()
        self._app.state.shutdown_event = self._shutdown

    def connect(self, client, *, params=None, headers=None) -> SseConnection:
        connection = SseConnection(client, params, headers)
        self._connections.append(connection)
        return connection

    def _queues(self):
        return [queue for queues in list(self._publisher._subscribers.values()) for queue in queues]

    def wait_subscribed(self) -> None:
        """Wait until a stream has registered its subscription."""
        from testkit import wait

        wait.until(lambda: bool(self._queues()), timeout=20, message="no stream subscribed")

    def deliver(self, event) -> int:
        """Publish until a stream is subscribed to receive it, then wait until it has been taken.

        Returns how many streams the event was queued for. Once this returns, the stream has the event
        in hand, so ending the stream afterwards cannot drop it.
        """
        from testkit import wait

        publish = (self._publisher.broadcast_event_threadsafe if event.audience == "*"
                   else self._publisher.publish_event_threadsafe)
        # Register the stream loop before publishing from the test thread.
        self.wait_subscribed()
        queued = []

        def attempt():
            count = publish(event)
            if count > 0:
                queued.append(count)
            return bool(queued)

        wait.until(attempt, timeout=20, message="no stream subscribed")
        wait.until(lambda: all(queue.empty() for queue in self._queues()), timeout=20,
                   message="the stream did not take the event")
        return queued[0]

    def stop(self) -> None:
        """Shut the server down for the streams that are open now; later connections get a fresh signal."""
        loop = self._publisher._main_loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._shutdown.set)
        else:
            self._shutdown.set()
        self._install_shutdown_event()

    def close(self) -> None:
        self.stop()
        for connection in self._connections:
            connection.join(10)
        del self._app.state.shutdown_event


@pytest.fixture
def sse_server(app, monkeypatch):
    """Live SSE connections: ``connect(client)``, ``deliver(event)``, ``stop()``."""
    from flowgate.infra.events import publisher

    # subscribe() records the running loop; keep that out of the next test.
    monkeypatch.setattr(publisher, "_main_loop", publisher._main_loop)
    server = SseServer(app, publisher)
    yield server
    server.close()


@pytest.fixture
def stopped_server(app):
    """The server is shutting down: an accepted stream ends at once instead of waiting for events."""
    shutdown = asyncio.Event()
    shutdown.set()
    app.state.shutdown_event = shutdown
    yield shutdown
    del app.state.shutdown_event


@pytest.fixture
def fast_heartbeat(monkeypatch):
    """An idle stream pings (and re-checks the login) every few milliseconds instead of every 30 seconds."""
    from flowgate.infra.events import sse_routes

    monkeypatch.setattr(sse_routes, "_SSE_HEARTBEAT_TIMEOUT", HEARTBEAT_SECONDS)


class AuthLookup:
    """Switch for the user lookup the stream route runs at connect and at every re-check."""

    def __init__(self):
        self.down = False
        self.remaining = None
        self.failures = 0

    def fail(self, times: "int | None" = None) -> None:
        """Make the lookups fail: for ever, or for the next ``times`` lookups only."""
        self.down, self.remaining = True, times

    def restore(self) -> None:
        self.down, self.remaining = False, None

    def should_fail(self) -> bool:
        if not self.down:
            return False
        if self.remaining is not None:
            if self.remaining <= 0:
                self.restore()
                return False
            self.remaining -= 1
        self.failures += 1
        return True


@pytest.fixture
def auth_lookup(monkeypatch):
    """The database is reachable until ``auth_lookup.fail()``: then the stream's lookups raise."""
    from flowgate.infra.events import sse_routes

    lookup = AuthLookup()
    original = sse_routes._load_user

    def load_user(user_id):
        if lookup.should_fail():
            raise RuntimeError("database unreachable")
        return original(user_id)

    monkeypatch.setattr(sse_routes, "_load_user", load_user)
    return lookup
