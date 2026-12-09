"""flowgate.app.http.request_scope_middleware: one request is one database read scope (not the event stream)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flowgate.app.http.request_scope_middleware import RequestScopeMiddleware
from flowgate.infra.db import request_cache


@pytest.fixture
def site():
    app = FastAPI()

    def label() -> dict:
        scope = request_cache.current()
        return {"label": scope.label if scope else None}

    @app.get("/sync")
    def sync_endpoint():
        return label()

    @app.get("/async")
    async def async_endpoint():
        return label()

    @app.get("/flowgate/api/v1/events")
    async def event_stream_endpoint():
        return label()

    @app.get("/boom")
    def boom():
        raise RuntimeError("endpoint failed")

    app.add_middleware(RequestScopeMiddleware)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_scope_reaches_a_synchronous_endpoint(site):
    assert site.get("/sync").json() == {"label": "GET /sync"}


def test_scope_reaches_an_asynchronous_endpoint(site):
    assert site.get("/async").json() == {"label": "GET /async"}


def test_event_stream_gets_no_scope(site):
    assert site.get("/flowgate/api/v1/events").json() == {"label": None}


def test_each_request_has_a_scope_of_its_own(site):
    first = site.get("/sync").json()
    second = site.get("/async").json()

    assert (first["label"], second["label"]) == ("GET /sync", "GET /async")


def test_scope_ends_with_the_response(site):
    site.get("/async")

    assert request_cache.current() is None


def test_scope_ends_when_the_endpoint_fails(site):
    response = site.get("/boom")

    assert response.status_code == 500
    assert request_cache.current() is None
