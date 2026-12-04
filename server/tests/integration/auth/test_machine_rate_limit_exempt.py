"""Agent (machine) routes are exempt from the per-address rate limit.

A per-client-address limit on POST /agent/jobs/claim answered 429 for a whole
window while heartbeats (a separate counter) kept the Agent online, so the
claim never reached the server and the queued AI-run Job timed out as
claim_polling_stopped. Machine routes are authenticated before the limiter
runs; only public and user routes stay limited.
"""
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware, _find_route_handler, _should_exempt
from slowapi.util import get_remote_address

from flowgate.account.identity.auth import access_boundary as boundary

pytestmark = pytest.mark.area("platform.auth")

MACHINE_ROUTES = {
    "POST /api/v1/agent/heartbeat",
    "POST /api/v1/agent/jobs/claim",
    "POST /api/v1/agent/jobs/{job_id}/{attempt_id}/lease",
    "POST /api/v1/agent/jobs/{job_id}/{attempt_id}/started",
    "POST /api/v1/agent/jobs/{job_id}/{attempt_id}/report",
}


def _scope(method, path):
    return {"type": "http", "method": method, "path": path, "root_path": "",
            "query_string": b"", "headers": []}


def _middleware_exempts(app, limiter, method, path):
    # The same lookup SlowAPIMiddleware.dispatch performs for a request.
    return _should_exempt(limiter, _find_route_handler(app.routes, _scope(method, path)))


def test_inventory_machine_routes_are_the_agent_routes():
    assert {key for key, policy in boundary.INVENTORY.items() if policy == "machine"} == MACHINE_ROUTES


def test_server_app_exempts_exactly_the_machine_routes(monkeypatch):
    import os
    # Importing the server app publishes the Agent pepper id; restore it afterwards.
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", os.environ.get("FLOWGATE_AGENT_PEPPER_ID", "primary"))
    from routers.main import CONTEXT, app, limiter

    assert app.state.limiter is limiter
    context = CONTEXT.rstrip("/")
    for key in MACHINE_ROUTES:
        method, path = key.split(" ", 1)
        path = context + path.replace("{job_id}", "job_1").replace("{attempt_id}", "att_1")
        assert _middleware_exempts(app, limiter, method, path), key
    # Enrollment is public and unauthenticated: it stays limited, as do user routes.
    for method, path in (("POST", "/api/v1/agent/enrollments"),
                         ("POST", "/api/v1/system/agents/agent_1/enrollments"),
                         ("GET", "/api/v1/system/agents")):
        assert not _middleware_exempts(app, limiter, method, context + path), path

    exempt_names = set(limiter._exempt_routes)
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        name = f"{endpoint.__module__}.{endpoint.__name__}"
        policies = set(getattr(route, "access_policies", {}).values())
        if policies != {"machine"}:
            assert name not in exempt_names, f"{route.path} {sorted(route.methods or [])}"


def _small_app(limit):
    limiter = Limiter(key_func=get_remote_address, default_limits=[limit])
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.add_middleware(SlowAPIMiddleware)

    @app.post("/agent/jobs/claim")
    def claim(request: Request):
        return {"ok": True}

    @app.post("/agent/enrollments")
    def enroll(request: Request):
        return {"ok": True}

    for route in app.routes:
        if getattr(route, "path", None) == "/agent/jobs/claim":
            route.access_policies = {"POST": "machine"}
        elif getattr(route, "path", None) == "/agent/enrollments":
            route.access_policies = {"POST": "public"}
    return app, limiter


def test_exempt_machine_route_is_never_rate_limited():
    app, limiter = _small_app("2/minute")
    exempted = boundary.exempt_machine_routes(app, limiter)
    assert exempted == [f"{__name__}.claim"]
    with TestClient(app) as client:
        assert [client.post("/agent/jobs/claim").status_code for _ in range(6)] == [200] * 6
        assert [client.post("/agent/enrollments").status_code for _ in range(3)] == [200, 200, 429]


def test_handler_shared_with_a_non_machine_route_is_refused():
    app, limiter = _small_app("2/minute")
    shared = next(r for r in app.routes if getattr(r, "path", None) == "/agent/jobs/claim").endpoint
    app.add_api_route("/user/claim", shared, methods=["POST"])
    with pytest.raises(RuntimeError, match="shared with other routes"):
        boundary.exempt_machine_routes(app, limiter)
    assert not limiter._exempt_routes
