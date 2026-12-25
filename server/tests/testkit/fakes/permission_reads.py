"""Stand-ins for the combined permission request: a part whose read fails or waits, and its body as it is sent."""
from __future__ import annotations

import asyncio
import threading

import pytest

HOLD_LIMIT_SECONDS = 10
ROUTES = {"me": "me", "project": "get_project_capabilities", "projects": "list_projects_endpoint",
          "workspaces": "list_workspaces"}


class PermissionReads:
    def __init__(self, patch):
        self._patch = patch

    def _before(self, part: str, step) -> None:
        from flowgate.app.http import capability_routes

        read = getattr(capability_routes, ROUTES[part])

        def stepped(*args, **kwargs):
            step()
            return read(*args, **kwargs)

        self._patch.setattr(capability_routes, ROUTES[part], stepped)

    def fail(self, part: str, error: Exception) -> None:
        """Reading ``part`` raises ``error``."""

        def step():
            raise error

        self._before(part, step)

    def hold(self, part: str, error: "Exception | None" = None):
        """``part`` waits until the returned function is called; then it is read, or raises ``error``."""
        released = threading.Event()

        def step():
            if not released.wait(HOLD_LIMIT_SECONDS):
                raise AssertionError(f"{part} was never released")
            if error is not None:
                raise error

        self._before(part, step)
        return released.set


@pytest.fixture
def permission_reads(monkeypatch):
    return PermissionReads(monkeypatch)


def get_as_sent(client, path: str, query: str, on_chunk) -> int:
    """GET ``path`` straight from the app of ``client``: ``on_chunk(bytes)`` runs as each piece of the body is sent.

    The HTTP test client hands a body over only when it is complete. Returns the status.
    """
    statuses: list[int] = []

    async def exchange():
        asked = asyncio.Event()

        async def receive():
            if asked.is_set():
                await asyncio.Event().wait()
            asked.set()
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])
            elif message.get("body"):
                on_chunk(message["body"])

        url = client.url(path)
        await client.http.app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
            "path": url, "raw_path": url.encode(), "root_path": "", "query_string": query.encode(),
            "headers": [(b"host", b"testserver"), (b"authorization", f"Bearer {client.token}".encode())],
            "client": ("testclient", 50000), "server": ("testserver", 80)}, receive, send)

    asyncio.run(asyncio.wait_for(exchange(), timeout=3 * HOLD_LIMIT_SECONDS))
    return statuses[0]
