"""The help site: its two settings, the address the menus open, the zip and the pages below ``/help/``."""
import io
import zipfile

import pytest

from testkit.fakes.boot import LOGIN_HTML, SECRET_TEXT, client_dist  # noqa: F401 -- fixture

HOME, TUTORIAL = "<html>help home</html>", "<html>help tutorial</html>"
PAGES = {"index.html": "<html>choose a language</html>", "ko/index.html": HOME, "ko/tutorial/index.html": TUTORIAL,
         "assets/site.css": "body{}"}
NO_CACHE = "no-cache, max-age=0"
ADDRESS = "https://example.com/help/"


def write_build(dist):
    for name, text in PAGES.items():
        path = dist / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def built(help_dist):
    """A small built help site with a secret file next to its folder."""
    write_build(help_dist)
    (help_dist.parent / "secret.env").write_text(SECRET_TEXT, encoding="utf-8")
    return help_dist


@pytest.fixture
def site_client(app, store):
    """Asked at the site root without signing in (the API client adds the ``/flowgate`` prefix)."""
    from starlette.testclient import TestClient

    return TestClient(app, raise_server_exceptions=False, follow_redirects=False)


@pytest.fixture
def save(client, saved_values_apply):
    """``save(help_location=..., help_url=...)`` stores the values through the settings API."""
    return lambda **updates: client.patch("/api/v1/system/runtime-settings", json={"updates": updates})


def help_values(response):
    return {item["key"]: item["value"] for item in response.json()["items"] if item["key"].startswith("help_")}


# ── settings ─────────────────────────────────────────────────────────────────

def test_the_help_site_is_internal_without_an_address_at_first(client, saved_values_apply):
    items = {item["key"]: item for item in client.get("/api/v1/system/runtime-settings").json()["items"]}

    assert [items["help_location"][name] for name in ("kind", "value", "default")] == ["choice", "internal", "internal"]
    assert [items["help_url"][name] for name in ("kind", "value", "default")] == ["url", "", ""]


@pytest.mark.parametrize("given, stored", [
    ("https://example.com/help", ADDRESS), (ADDRESS, ADDRESS), ("  https://example.com/help//  ", ADDRESS),
    ("http://10.0.0.5:8080", "http://10.0.0.5:8080/"), ("", ""), ("   ", ""),
    ("http://[::1]:8080/help", "http://[::1]:8080/help/"), ("https://도움말.example.com", "https://도움말.example.com/"),
    ("https://ex%61mple.com/a%20b", "https://ex%61mple.com/a%20b/"),
])
def test_an_address_is_stored_with_one_closing_slash(save, given, stored):
    response = save(help_url=given)

    assert response.status_code == 200
    assert help_values(response)["help_url"] == stored


@pytest.mark.parametrize("address", [
    "javascript:alert(1)", "ftp://example.com/help/", "example.com/help/", "//example.com/help/", "https://",
    "https:///help/", "https://:8080/", "https://user@example.com/", "https://user:secret@example.com/",
    "https://@example.com/", "https://example.com/?page=1", "https://example.com/?", "https://example.com/#top",
    "https://example.com/#", "https://example.com:port/", "https://exa\nmple.com/", "https://example.com/a b/",
    "https://example.com\\help/", True,
    # hosts a browser cannot read: decoded to a blank, a control character or a separator, or not decodable
    "https://%20/", "https://exa%20mple.com/", "https://exa%00mple.com/", "https://exa%0Ample.com/",
    "https://example.com%2Fhelp/", "https://user%40example.com/", "https://example.com%3A8080/",
    "https://example.com%EF%BC%8Fhelp/", "https://%E3%80%80/", "https://%C2%AD/",
    "https://%/", "https://%zz.example.com/", "https://example.com%2/", "https://%2520/", "https://%FF/",
    "https://exa<mple.com/", "https://./", "http://[fe80::1%25eth0]/", "http://[::zz]/",
])
def test_an_address_that_is_not_a_plain_web_address_is_refused(client, save, address):
    save(help_url=ADDRESS)

    response = save(help_url=address)

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "runtime_setting_invalid", "key": "help_url",
                                         "reason": "not_http_url", "params": {}}
    assert help_values(client.get("/api/v1/system/runtime-settings"))["help_url"] == ADDRESS


@pytest.mark.parametrize("value", ["elsewhere", "", "External", True, ["internal"]])
def test_a_location_other_than_the_two_is_refused(save, value):
    response = save(help_location=value)

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "runtime_setting_invalid", "key": "help_location",
                                         "reason": "not_choice", "params": {}}


# ── the address the menus open ───────────────────────────────────────────────

@pytest.mark.parametrize("saved, address", [
    ({}, "/help/"),
    ({"help_location": "external"}, "/help/"),
    ({"help_location": "external", "help_url": ""}, "/help/"),
    ({"help_location": "internal", "help_url": ADDRESS}, "/help/"),
    ({"help_location": "external", "help_url": "https://example.com/help"}, ADDRESS),
])
def test_a_user_without_system_rights_reads_only_the_address(save, user_client, saved, address):
    assert save(**saved).status_code == 200

    response = user_client.get("/api/v1/system/help")

    assert response.status_code == 200
    assert response.json() == {"base_url": address}


def test_reading_the_address_requires_signing_in(anon_client):
    assert anon_client.get("/api/v1/system/help").status_code == 401


# ── the zip ──────────────────────────────────────────────────────────────────

def test_the_zip_holds_exactly_the_files_of_the_build(client, built, set_env):
    set_env("APP_VERSION", "9.8.7")

    response = client.get("/api/v1/system/help/download")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="flowgate-help-v9.8.7.zip"'
    with zipfile.ZipFile(io.BytesIO(response.content)) as packed:
        assert {name: packed.read(name).decode() for name in packed.namelist()} == PAGES


def test_the_zip_leaves_out_a_link_to_a_file_outside_the_build(client, built):
    (built / "ko" / "leak.txt").symlink_to(built.parent / "secret.env")

    response = client.get("/api/v1/system/help/download")

    assert response.status_code == 200
    assert set(zipfile.ZipFile(io.BytesIO(response.content)).namelist()) == set(PAGES)


def test_the_zip_is_404_with_a_code_without_a_build(client, help_dist):
    response = client.get("/api/v1/system/help/download")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "help_not_built"}


def test_a_start_page_that_links_outside_the_build_is_no_build(client, site_client, built):
    (built / "index.html").unlink()
    (built / "index.html").symlink_to(built.parent / "secret.env")

    response = client.get("/api/v1/system/help/download")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "help_not_built"}
    assert [site_client.get(url).status_code for url in ("/help", "/help/", "/help/ko/")] == [404] * 3


def test_a_start_page_that_links_inside_the_build_is_a_build(client, site_client, built):
    (built / "index.html").unlink()
    (built / "index.html").symlink_to(built / "ko" / "index.html")

    response = client.get("/api/v1/system/help/download")

    assert response.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(response.content)).read("index.html").decode() == HOME
    assert site_client.get("/help/").text == HOME


def test_only_an_administrator_downloads_the_zip(user_client, anon_client, built):
    assert user_client.get("/api/v1/system/help/download").status_code == 403
    assert anon_client.get("/api/v1/system/help/download").status_code == 401


# ── the pages below /help/ ───────────────────────────────────────────────────

@pytest.mark.parametrize("url, text", [
    ("/help/", PAGES["index.html"]), ("/help/ko/", HOME), ("/help/ko/index.html", HOME), ("/help/ko/tutorial/", TUTORIAL),
])
def test_pages_open_without_signing_in_and_are_checked_again_every_time(site_client, built, url, text):
    response = site_client.get(url)

    assert (response.status_code, response.text) == (200, text)
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == NO_CACHE


def test_a_file_of_the_build_is_served_with_its_own_type(site_client, built):
    response = site_client.get("/help/assets/site.css")

    assert (response.status_code, response.text) == (200, "body{}")
    assert response.headers["content-type"].startswith("text/css")


def test_the_bare_address_goes_to_the_one_with_a_slash(site_client, built):
    response = site_client.get("/help")

    assert (response.status_code, response.headers["location"]) == (302, "/help/")


@pytest.mark.parametrize("url, target", [
    ("/help/ko/tutorial", "/help/ko/tutorial/"),
    ("/help/ko/tutorial?q=a%20b", "/help/ko/tutorial/?q=a%20b"),
    ("/help/ko//tutorial", "/help/ko/tutorial/"),
])
def test_a_folder_without_a_slash_goes_to_the_one_with_a_slash(site_client, built, url, target):
    response = site_client.get(url)

    assert (response.status_code, response.headers["location"]) == (302, target)


@pytest.mark.parametrize("url", ["/help//example.com", "/help/%2Fexample.com", "/help//example.com/", "/help/%5C%5Cexample.com"])
def test_no_address_below_help_leads_to_another_site(site_client, built, url):
    response = site_client.get(url)

    assert response.status_code == 404
    assert "location" not in response.headers


@pytest.mark.parametrize("url", ["/help/ko/nothing/", "/help/nothing.js", "/help/assets/", "/help/assets",
                                 "/help/ko/index.html/"])
def test_a_missing_page_is_404_and_not_the_sign_in_page(site_client, client_dist, built, url):  # noqa: F811
    response = site_client.get(url)

    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


@pytest.mark.parametrize("url", ["/help/%2e%2e/secret.env", "/help/ko/%2e%2e/%2e%2e/secret.env",
                                 "/help/..%2fsecret.env", "/help/ko/leak.txt", "/help/linked/secret.env"])
def test_a_file_outside_the_build_is_never_served(site_client, built, url):
    (built / "ko" / "leak.txt").symlink_to(built.parent / "secret.env")
    (built / "linked").symlink_to(built.parent, target_is_directory=True)

    response = site_client.get(url)

    assert response.status_code == 404
    assert SECRET_TEXT not in response.text


def test_nothing_is_served_while_an_external_address_is_in_use(site_client, save, built):
    save(help_location="external")
    assert site_client.get("/help/ko/").status_code == 200

    save(help_url=ADDRESS)
    closed = [site_client.get(url) for url in ("/help", "/help/", "/help/ko/", "/help/ko/tutorial", "/help/assets/site.css")]
    assert [(response.status_code, "location" in response.headers) for response in closed] == [(404, False)] * 5

    save(help_location="internal")
    assert site_client.get("/help/ko/").status_code == 200


def test_a_build_made_after_the_start_opens_without_a_restart(site_client, client_dist, help_dist):  # noqa: F811
    assert site_client.get("/help").status_code == 404
    assert site_client.get("/help/ko/").status_code == 404

    write_build(help_dist)

    assert site_client.get("/help/ko/").text == HOME


@pytest.mark.parametrize("url", ["/helpdesk", "/helpdesk/ko/", "/help-me"])
def test_an_address_that_only_starts_with_help_is_left_alone(site_client, client_dist, built, url):  # noqa: F811
    response = site_client.get(url)

    assert (response.status_code, response.text) == (200, LOGIN_HTML)
