"""Agent (machine) routes, the follow reads of the settings screen, the lists of the notification bell and the help
site: the rate limit must not refuse them.

A claim answered 429 for a whole window while heartbeats kept the Agent online, so the queued job timed
out unclaimed. Machine routes are authenticated before the limiter; public and user routes stay limited.
A tool install or login is read once a second, which used up the hourly limit before the person was done.
Every help page loads the same files, so people sharing one address would use up the limit of those files.
The bell reads its lists every five seconds, so new questions stopped showing a few minutes after the app was opened.

The suite runs the assembled app with a very high default limit (one address issues every request), so the
behaviour is observed on a small app that mounts the real route handlers behind a limiter allowing two
requests a minute and exempted by the server's own ``exempt_machine_routes``. The follow reads, the bell's lists
and the help site are marked by the access boundary, so they are observed behind it, with every route of the server
mounted.
"""
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.testclient import TestClient

from config import settings
from flowgate.account.identity.auth.access_boundary import (
    FOLLOW_ROUTES,
    HELP_ROUTES,
    NOTIFICATION_ROUTES,
    AccessBoundaryMiddleware,
    exempt_machine_routes,
)

CONTEXT = settings.CONTEXT.rstrip("/")
ALLOWED = 2
MACHINE = [
    ("POST", "/api/v1/agent/heartbeat", "/api/v1/agent/heartbeat"),
    ("POST", "/api/v1/agent/jobs/claim", "/api/v1/agent/jobs/claim"),
    ("POST", "/api/v1/agent/jobs/{job_id}/{attempt_id}/lease", "/api/v1/agent/jobs/job_1/att_1/lease"),
    ("POST", "/api/v1/agent/jobs/{job_id}/{attempt_id}/started", "/api/v1/agent/jobs/job_1/att_1/started"),
    ("POST", "/api/v1/agent/jobs/{job_id}/{attempt_id}/report", "/api/v1/agent/jobs/job_1/att_1/report"),
]
LIMITED = [
    ("POST", "/api/v1/agent/enrollments", "/api/v1/agent/enrollments"),   # public: nobody is authenticated yet
    ("POST", "/api/v1/system/agents/{aid}/enrollments", "/api/v1/system/agents/agent_1/enrollments"),  # a user route
    ("GET", "/api/v1/system/agents", "/api/v1/system/agents"),
    ("GET", "/auth/me", "/auth/me"),
]
FOLLOWED = ["/api/v1/system/tools/installs/any", "/api/v1/system/tools/logins/any"]
BELL_LISTS = ["/api/v1/q", "/api/v1/notifications", "/api/v1/merge-items", "/api/v1/ai-invoke/active-all",
              "/api/v1/ai-invoke/flow-activity"]


def paced_copy(app, keep=None):
    """``(client, limiter, exempted)``: the real handlers of ``app`` (all, or those in ``keep``) behind a
    strict limiter; ``exempted`` is what ``exempt_machine_routes`` reports as exempt."""
    limiter = Limiter(key_func=get_remote_address, default_limits=[f"{ALLOWED}/minute"])
    small = FastAPI()
    small.state.limiter = limiter
    small.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    small.add_middleware(SlowAPIMiddleware)
    for route in app.routes:
        if isinstance(route, APIRoute) and (keep is None or route.path in keep):
            small.router.routes.append(route)
    exempted = exempt_machine_routes(small, limiter)
    return TestClient(small, raise_server_exceptions=False), exempted


def paced_server(app, token: str) -> TestClient:
    """Every route of ``app``, the client fallback included, behind the access boundary and a strict limiter."""
    small = FastAPI()
    small.state.limiter = Limiter(key_func=get_remote_address, default_limits=[f"{ALLOWED}/minute"])
    small.add_middleware(SlowAPIMiddleware)
    small.router.routes[:] = app.routes
    small.add_middleware(AccessBoundaryMiddleware, routes=small.routes, context=CONTEXT)
    return TestClient(small, raise_server_exceptions=False, headers={"Authorization": f"Bearer {token}"})


def statuses(client, method: str, path: str, count: int) -> list[int]:
    return [client.request(method, CONTEXT + path).status_code for _ in range(count)]


@pytest.mark.parametrize("method,template,path", MACHINE)
def test_machine_route_is_never_refused_by_the_rate_limit(app, method, template, path):
    client, _ = paced_copy(app, {CONTEXT + template})

    assert 429 not in statuses(client, method, path, ALLOWED * 4)


@pytest.mark.parametrize("method,template,path", LIMITED)
def test_public_and_user_routes_stay_rate_limited(app, method, template, path):
    client, _ = paced_copy(app, {CONTEXT + template})

    codes = statuses(client, method, path, ALLOWED + 2)

    assert 429 not in codes[:ALLOWED]
    assert codes[ALLOWED:] == [429, 429]


@pytest.mark.parametrize("path", FOLLOWED)
def test_following_a_tool_uses_up_no_limit_and_leaves_the_cancel_free(app, client, path):
    server = paced_server(app, client.token)

    followed = statuses(server, "GET", path, ALLOWED * 4)
    cancelled = statuses(server, "DELETE", path, ALLOWED + 1)

    assert followed == [404] * (ALLOWED * 4)
    assert cancelled == [404] * ALLOWED + [429]


@pytest.mark.parametrize("path", BELL_LISTS)
def test_lists_of_the_notification_bell_are_never_refused_by_the_rate_limit(app, client, path):
    server = paced_server(app, client.token)

    assert statuses(server, "GET", path, ALLOWED * 4) == [200] * (ALLOWED * 4)


def test_other_reads_of_a_signed_in_user_stay_rate_limited(app, client):
    server = paced_server(app, client.token)

    assert statuses(server, "GET", "/api/v1/system/tools", ALLOWED + 1)[ALLOWED:] == [429]


@pytest.mark.parametrize("path", [FOLLOWED[0], *BELL_LISTS])
def test_unlimited_read_without_sign_in_is_refused(app, path):
    server = paced_server(app, "")

    assert statuses(server, "GET", path, ALLOWED * 2) == [401] * (ALLOWED * 2)


@pytest.mark.parametrize("path", ["/help", "/help/", "/help/assets/site.css"])
def test_help_site_is_never_refused_by_the_rate_limit(app, store, path):
    server = paced_server(app, "")

    codes = {server.get(path, follow_redirects=False).status_code for _ in range(ALLOWED * 4)}

    assert codes <= {200, 302, 404}


def test_other_public_pages_stay_rate_limited(app, store):
    server = paced_server(app, "")

    codes = [server.get("/login", follow_redirects=False).status_code for _ in range(ALLOWED + 1)]

    assert 429 not in codes[:ALLOWED]
    assert codes[ALLOWED:] == [429]


def test_every_unlimited_route_is_a_route_of_the_server(app):
    served = {f"{method} {route.path_format.removeprefix(CONTEXT)}" for route in app.routes
              if isinstance(route, APIRoute) for method in route.methods}

    assert FOLLOW_ROUTES | HELP_ROUTES | NOTIFICATION_ROUTES <= served


def test_exempt_handlers_are_exactly_the_five_machine_handlers(app):
    _, exempted = paced_copy(app)

    machine = set()
    for route in app.routes:
        if isinstance(route, APIRoute) and any(route.path == CONTEXT + template and method in route.methods
                                              for method, template, _ in MACHINE):
            machine.add(f"{route.endpoint.__module__}.{route.endpoint.__name__}")

    assert len(machine) == len(MACHINE)
    assert set(exempted) == machine


def test_handler_shared_by_a_machine_route_and_another_route_is_refused_at_start():
    shared_app = FastAPI()

    def shared():
        return {}

    shared_app.add_api_route("/machine", shared, methods=["POST"])
    shared_app.add_api_route("/other", shared, methods=["POST"])
    routes = [route for route in shared_app.routes if isinstance(route, APIRoute)]
    routes[0].access_policies = {"POST": "machine"}
    routes[1].access_policies = {"POST": "public"}

    with pytest.raises(RuntimeError, match="shared with other routes"):
        exempt_machine_routes(shared_app, Limiter(key_func=get_remote_address))
