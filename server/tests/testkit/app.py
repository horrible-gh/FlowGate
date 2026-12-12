"""The really assembled application and HTTP clients for it.

``app`` is ``routers.main.app``: every router, middleware and exception handler as the server
mounts them. Requests go through ``ApiClient``; paths are written without the server context
prefix (``client.get("/api/v1/projects")``), which the client adds.
"""
from __future__ import annotations

import pytest

from testkit import seed
from testkit.plugin import limits


class ApiClient:
    """HTTP client bound to the assembled app. ``login`` signs in through the real login route."""

    def __init__(self, app, context: str):
        from starlette.testclient import TestClient

        # A server error is returned as the 500 response a real client would see.
        self.http = TestClient(app, raise_server_exceptions=False)
        self.context = context.rstrip("/")
        self.token: str | None = None
        self.user: dict | None = None

    def url(self, path: str) -> str:
        if not path.startswith("/"):
            raise ValueError(f"path must start with '/': {path!r}")
        if self.context and (path == self.context or path.startswith(self.context + "/")):
            return path
        return self.context + path

    def request(self, method: str, path: str, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        if self.token and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {self.token}"
        return self.http.request(method, self.url(path), headers=headers, **kwargs)

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def login(self, user: dict, password: str | None = None) -> dict:
        """Sign in as a ``seed.users`` user and keep its access token for later requests."""
        response = self.http.post(
            self.url("/auth/login"),
            json={"username": user["username"], "password": password or user["password"]},
        )
        body = response.json()
        if response.status_code != 200 or "access_token" not in body:
            raise AssertionError(f"login failed for {user['username']}: {response.status_code} {body}")
        self.token, self.user = body["access_token"], user
        return body

    def logout(self) -> None:
        self.token, self.user = None, None


@pytest.fixture(scope="session")
def app():
    """The assembled FastAPI application. Imported once; the import time is not file time."""
    with limits.session_prep():
        from routers.main import app as assembled
    return assembled


@pytest.fixture
def api_client(app, store):
    """Factory for clients of this test: ``api_client()`` is anonymous, ``api_client(user)`` is signed in,
    ``api_client(token=raw)`` sends a worker token (``seed.tokens``) as its bearer."""
    from config import settings

    def make(user: dict | None = None, *, token: str | None = None) -> ApiClient:
        client = ApiClient(app, settings.CONTEXT)
        if user is not None:
            client.login(user)
        elif token is not None:
            client.token = token
        return client

    return make


@pytest.fixture
def admin_user(store) -> dict:
    """A system administrator created through the user service."""
    return seed.users.create_admin()


@pytest.fixture
def client(api_client, admin_user) -> ApiClient:
    """A client signed in as ``admin_user``."""
    return api_client(admin_user)
