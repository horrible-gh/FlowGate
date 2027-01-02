"""Which language a request gets: the worker token's, ``X-Locale``, ``Accept-Language``, then ko."""
import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from flowgate.app.http.locale_middleware import LocaleMiddleware, worker_bearer
from flowgate.shared import locale as request_locale
from testkit import seed


async def _echo(request):
    return JSONResponse({"header": request.headers.get("x-locale"), "current": request_locale.current_locale()})


class _Refuse:
    """An access boundary that answers by itself, in the language it was given."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        await JSONResponse({"current": request_locale.current_locale()}, status_code=403)(scope, receive, send)


def _probe(*inner):
    app = Starlette(routes=[Route("/api/v1/events", _echo)],
                    middleware=[Middleware(LocaleMiddleware), *(Middleware(layer) for layer in inner)])
    return TestClient(app)


@pytest.fixture
def probe():
    return _probe()


@pytest.mark.parametrize("headers, expected", [
    ({"X-Locale": "en"}, "en"),
    ({"Accept-Language": "en"}, "en"),
    ({"X-Locale": "ja", "Accept-Language": "en"}, "ja"),
    ({}, None),
    ({"X-Locale": "zz", "Accept-Language": "en"}, "ko"),
    ({"X-Locale": "en-US"}, "en"),
    ({"X-Locale": "EN"}, "en"),
    ({"X-Locale": "", "Accept-Language": "en"}, "en"),
    ({"Accept-Language": "en-US,en;q=0.9"}, "en"),
    ({"Accept-Language": "fr,ja;q=0.8"}, "ja"),
    ({"Accept-Language": "*"}, None),
    ({"Accept-Language": "en;q=0"}, None),
    ({"Accept-Language": "en;q=0, ja"}, "ja"),
    ({"Accept-Language": "en;q=high;;, ???"}, None),
])
def test_headers_decide_the_language(probe, headers, expected):
    response = probe.get("/api/v1/events", headers=headers)

    assert response.json() == {"header": expected, "current": expected or "ko"}
    assert request_locale.current_locale() == "ko"


def test_a_refusal_of_an_inner_layer_already_has_the_language():
    response = _probe(_Refuse).get("/api/v1/events", headers={"Accept-Language": "ja"})

    assert response.status_code == 403 and response.json() == {"current": "ja"}


def test_the_app_decides_the_language_before_its_access_and_write_boundaries(app):
    order = [middleware.cls.__name__ for middleware in app.user_middleware]

    assert order.index("LocaleMiddleware") < order.index("AccessBoundaryMiddleware")
    assert order.index("LocaleMiddleware") < order.index("GroupMutationPolicyMiddleware")


@pytest.mark.parametrize("authorization, path, expected", [
    ("Bearer opaque-worker-token", "/api/v1/help", "opaque-worker-token"),
    ("Bearer head.payload.signature", "/api/v1/help", None),
    ("Bearer machine-credential", "/flowgate/api/v1/agent/heartbeat", None),
    ("Basic abc", "/api/v1/help", None),
])
def test_only_a_worker_token_is_looked_up(authorization, path, expected):
    assert worker_bearer({"path": path, "headers": [(b"authorization", authorization.encode())]}) == expected


@pytest.fixture
def issue(store, admin_user):
    """``issue(language)``: a worker token stored with ``language``; returns ``(raw token, token id)``."""
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    document = seed.documents.create_document(flow, admin_user, type_code="T")

    def make(language):
        from flowgate.account.identity.tokens import service

        made = service.issue(project=document["project_id"], group_id=document["group_id"], action_scope="edit",
                             doc_ref=document["doc_id"], issued_to=admin_user["user_id"],
                             continuation_locale=language)
        return made["raw_token"], made["token_id"]

    return make


@pytest.mark.parametrize("stored, headers, expected", [
    ("ja", {"X-Locale": "en"}, "ja"),
    ("ja", {"Accept-Language": "en"}, "ja"),
    ("ja", {}, "ja"),
    ("zz", {"X-Locale": "en"}, "ko"),
    ("en-US", {}, "en"),
    (None, {"Accept-Language": "en"}, "en"),
    (None, {}, None),
])
def test_the_token_language_comes_first_and_the_stored_value_stays(probe, store, issue, stored, headers, expected):
    raw, token_id = issue(stored)

    response = probe.get("/api/v1/events", headers={**headers, "Authorization": f"Bearer {raw}"})

    assert response.json() == {"header": expected, "current": expected or "ko"}
    assert store._fetch_one("SELECT continuation_locale FROM tokens WHERE token_id = ?",
                            [token_id])["continuation_locale"] == stored


def test_an_unknown_token_leaves_the_language_to_the_headers(probe, store):
    response = probe.get("/api/v1/events", headers={"Authorization": "Bearer nobody", "Accept-Language": "en"})

    assert response.status_code == 200 and response.json()["current"] == "en"
