"""The built client behind the API: sign-in page, SPA shell, old v0.1 addresses and the API's own 404.

The catch-all route (``GET /{full_path:path}``) is part of ``routers.main``. Where the build lives is
pointed at a folder of the test (``client_dist``), so no real build is needed.
"""
import pytest

from testkit.fakes.boot import INDEX_HTML, LOGIN_HTML, SECRET_TEXT

NO_CACHE = "no-cache, max-age=0"


@pytest.fixture
def site_client(app):
    """The assembled app asked at the site root (the API client adds the ``/flowgate`` prefix)."""
    from starlette.testclient import TestClient

    return TestClient(app, raise_server_exceptions=False)


# ââ sign-in page and SPA shell ââââââââââââââââââââââââââââââââââââââ

@pytest.mark.parametrize("url", [
    "/", "/login", "/login/", "/login?invite=abc123", "/login?next=%2Fapp%2Fprojects", "/?next=%2Fapp",
    "/some/old/bookmark",
])
def test_root_login_and_unknown_paths_serve_the_login_page(client_dist, site_client, url):
    response = site_client.get(url, follow_redirects=False)

    assert response.status_code == 200
    assert response.text == LOGIN_HTML
    assert response.headers["cache-control"] == NO_CACHE


def test_login_page_is_404_when_the_build_has_no_login_html(client_dist, site_client):
    client_dist.login.unlink()

    assert site_client.get("/login").status_code == 404
    assert site_client.get("/").status_code == 404


def test_login_page_is_404_without_a_build(missing_client_dist, site_client):
    assert site_client.get("/login").status_code == 404
    assert site_client.get("/some/path").status_code == 404


@pytest.mark.parametrize("url", ["/app", "/app/", "/app/projects/p1", "/app/login.html", "/app/index.html"])
def test_app_paths_serve_the_spa_shell(client_dist, site_client, url):
    response = site_client.get(url)

    assert response.status_code == 200
    assert response.text == INDEX_HTML
    assert response.headers["cache-control"] == NO_CACHE


def test_real_file_of_the_build_is_served_under_app(client_dist, site_client):
    response = site_client.get("/app/favicon.ico")

    assert response.status_code == 200
    assert response.content == b"ICO-BYTES"


def test_missing_asset_under_app_assets_is_404_not_the_shell(client_dist, site_client):
    response = site_client.get("/app/assets/main-oldhash.js")

    assert response.status_code == 404


def test_encoded_traversal_out_of_the_build_serves_the_shell_not_the_file(client_dist, site_client):
    response = site_client.get("/app/%2e%2e/server.env")

    assert response.status_code == 200
    assert SECRET_TEXT not in response.text
    assert response.text == INDEX_HTML


def test_empty_build_folder_is_404_like_a_missing_build(empty_client_dist, site_client):
    assert site_client.get("/app/").status_code == 404
    assert site_client.get("/login").status_code == 404


# ââ the API stays JSON ââââââââââââââââââââââââââââââââââââââââââââââ

@pytest.mark.parametrize("url", ["/flowgate/api/v1/does-not-exist", "/api/does-not-exist", "/flowgate/nothing-here"])
def test_missing_api_path_is_a_json_404(client_dist, site_client, url):
    response = site_client.get(url, follow_redirects=False)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("prefix", ["/api/v1", "/flowgate/api/v1"])
def test_write_to_a_missing_api_path_is_404_not_405(client_dist, site_client, method, prefix):
    response = site_client.request(method, prefix + "/runs/new-run/nodes/card/recover")

    assert response.status_code == 404


def test_write_to_a_client_path_is_405(client_dist, site_client):
    response = site_client.post("/app/designer")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"


# ââ v0.1 addresses ââââââââââââââââââââââââââââââââââââââââââââââââââ

REDIRECTS = [
    ("/main", "/app"),
    ("/main/", "/app"),
    ("/main/groups/abc/docs", "/app"),
    ("/main/foo", "/app"),
    ("/settings", "/app/settings"),
    ("/settings/", "/app/settings"),
    ("/settings/security", "/app/settings/me/security"),
    ("/settings/security/sessions", "/app/settings/me/security"),
    ("/settings/users", "/app/settings/system/users"),
    ("/settings/users/123", "/app/settings/system/users"),
    ("/settings/projects", "/app/settings/system/projects"),
    ("/settings/projects/p-1", "/app/settings/system/projects"),
    ("/settings/system/agents", "/app/settings/system/agents"),
    ("/settings/system/agents/a-1", "/app/settings/system/agents"),
    ("/settings/system/ai", "/app/ai"),
    ("/settings/system/ai/providers", "/app/ai"),
    ("/settings/system", "/app/settings/system/general"),
    ("/settings/system/env-vars", "/app/settings/system/general"),
    ("/settings/project", "/app/settings/project"),
    ("/settings/project/messages", "/app/settings/project"),
    ("/settings/ai-run-monitor", "/app/settings/me/account"),
    ("/settings/anything/else", "/app/settings"),
    ("/settings/document-types", "/app/settings"),
]


@pytest.mark.parametrize("url,target", REDIRECTS)
def test_v01_address_redirects_into_app(client_dist, site_client, url, target):
    response = site_client.get(url, follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == target


@pytest.mark.parametrize("url,target", [("/main", "/app"), ("/settings/users/9", "/app/settings/system/users")])
def test_v01_redirect_works_without_a_build(missing_client_dist, site_client, url, target):
    response = site_client.get(url, follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == target


def test_v01_redirect_keeps_the_query_string(client_dist, site_client):
    response = site_client.get("/settings/system/agents?agent=a-1", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "/app/settings/system/agents?agent=a-1"


@pytest.mark.parametrize("url", ["/mainframe", "/settingsx", "/settings-old", "/maintenance"])
def test_lookalike_of_a_v01_address_is_not_redirected(client_dist, site_client, url):
    response = site_client.get(url, follow_redirects=False)

    assert response.status_code == 200
    assert response.text == LOGIN_HTML
