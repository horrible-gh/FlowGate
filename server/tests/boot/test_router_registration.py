"""What the assembled app mounts: routers, the closing client route, the middleware order and error handlers.

The checks read the app object; no server process is started and no request needs a running lifespan.
"""
from fastapi import FastAPI

from config import settings
from testkit import rules

CONTEXT = settings.CONTEXT.rstrip("/")
# Outermost first: the request id wraps everything, the request scope sits outside the rate limit.
MIDDLEWARE_OUTSIDE_IN = ["RequestIdMiddleware", "ClientDisconnectMiddleware", "CORSMiddleware", "LocaleMiddleware",
                         "AccessBoundaryMiddleware", "GroupMutationPolicyMiddleware", "RequestScopeMiddleware",
                         "SlowAPIMiddleware", "CloseUploads"]
BOOT_ROUTES = {"POST /api/v1/client-reports/tree-read-failed", "POST /api/v1/client-reports/run-start-trouble",
               "POST /api/v1/storage/file", "POST /api/v1/storage/folder"}


def route_keys(application: FastAPI) -> set[tuple[str, str]]:
    return {(method, route.path) for route in application.routes
            if getattr(route, "methods", None) and getattr(route, "endpoint", None) is not None
            for method in route.methods - {"HEAD", "OPTIONS"}}


def test_include_routers_mounts_the_boot_routes_below_the_context():
    from flowgate.app.routers import include_routers

    fresh = FastAPI()
    include_routers(fresh)

    keys = route_keys(fresh)
    assert {("POST", CONTEXT + "/api/v1/storage/file"), ("POST", CONTEXT + "/api/v1/storage/folder")} <= keys
    assert ("POST", CONTEXT + "/api/v1/client-reports/tree-read-failed") in keys
    assert ("POST", CONTEXT + "/api/v1/client-reports/run-start-trouble") in keys


def test_every_router_route_of_the_server_app_comes_from_include_routers(app):
    from flowgate.app.routers import include_routers

    fresh = FastAPI()
    include_routers(fresh)

    assert route_keys(fresh) <= route_keys(app)


def test_boot_package_owns_the_client_report_and_storage_routes(app):
    routes = rules.app_routes(app, settings.CONTEXT)

    assert BOOT_ROUTES <= routes["boot"]


def test_routes_are_spread_over_the_server_packages(app):
    routes = rules.app_routes(app, settings.CONTEXT)

    expected = {"ai/agents", "ai/evaluation", "ai/groups", "ai/roles", "boot", "account/identity", "workspace/project"}
    assert expected <= {package for package, found in routes.items() if found}


def test_client_route_closes_the_route_list(app):
    last = app.routes[-1]

    assert last.path == "/{full_path:path}"
    assert last.methods == {"GET"}


def test_middleware_runs_in_the_documented_order(app):
    assert [middleware.cls.__name__ for middleware in app.user_middleware] == MIDDLEWARE_OUTSIDE_IN


def test_domain_errors_have_a_handler_for_the_whole_app(app):
    from flowgate.delivery.gate.merge.review import GitServiceError
    from flowgate.flow.workflow.pipeline.service import WorkflowSlotConflictError
    from flowgate.workspace.document.core.mutation_policy import MutationPolicyError
    from fastapi.exceptions import RequestValidationError

    handled = set(app.exception_handlers)

    assert {Exception, RequestValidationError, GitServiceError, MutationPolicyError,
            WorkflowSlotConflictError} <= handled


def test_app_checks_nul_input_for_every_route(app):
    from flowgate.app.http.input_validation import reject_nul_input

    assert [dependency.dependency for dependency in app.router.dependencies] == [reject_nul_input]


def test_rate_limiter_of_the_app_is_the_one_the_middleware_uses(app):
    from routers import main

    assert app.state.limiter is main.limiter
