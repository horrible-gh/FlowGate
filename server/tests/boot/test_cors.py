"""flowgate.app.http.cors: the allowed origin list and the credentials rule behind the CORS middleware."""
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from flowgate.app.http.cors import parse_allowed_origins, resolve_allow_credentials


@pytest.mark.parametrize("raw,origins", [
    ("", []), ("   ", []), (",,", []), ("*", ["*"]),
    ("https://a.example", ["https://a.example"]),
    (" https://a.example ,https://b.example, ", ["https://a.example", "https://b.example"]),
    ("https://a.example,,https://b.example", ["https://a.example", "https://b.example"]),
])
def test_origin_list_is_trimmed_and_blank_entries_are_dropped(raw, origins):
    assert parse_allowed_origins(raw) == origins


@pytest.mark.parametrize("origins,allowed", [(["*"], False), (["https://a.example"], True), ([], True),
                                              (["https://a.example", "*"], False)])
def test_credentials_are_never_combined_with_the_wildcard(origins, allowed):
    assert resolve_allow_credentials(origins) is allowed


def site_for(raw_origin: str) -> TestClient:
    """The CORS middleware set up the way the server sets it up, around one route."""
    origins = parse_allowed_origins(raw_origin)
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=resolve_allow_credentials(origins),
                       allow_methods=["*"], allow_headers=["*"])
    return TestClient(app)


def test_blank_setting_allows_no_cross_origin_request():
    response = site_for("").get("/ping", headers={"Origin": "https://evil.example"})

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_listed_origin_is_allowed_with_credentials_and_others_are_not():
    site = site_for("https://good.example")

    good = site.get("/ping", headers={"Origin": "https://good.example"})
    bad = site.get("/ping", headers={"Origin": "https://evil.example"})

    assert good.headers["access-control-allow-origin"] == "https://good.example"
    assert good.headers["access-control-allow-credentials"] == "true"
    assert "access-control-allow-origin" not in bad.headers


def test_every_listed_origin_is_allowed():
    site = site_for("https://a.example, https://b.example")

    answers = [site.get("/ping", headers={"Origin": origin}).headers.get("access-control-allow-origin")
               for origin in ("https://a.example", "https://b.example")]

    assert answers == ["https://a.example", "https://b.example"]


def test_wildcard_is_open_but_without_credentials():
    response = site_for("*").get("/ping", headers={"Origin": "https://anything.example"})

    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers
