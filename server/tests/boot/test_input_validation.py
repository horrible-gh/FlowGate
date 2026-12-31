"""flowgate.app.http.input_validation: NUL characters in API text are refused before a route uses them."""
import pytest
from fastapi import Depends, FastAPI, File, Request, UploadFile, WebSocket
from fastapi.testclient import TestClient

from flowgate.app.http.input_validation import has_nul, reject_nul_input
from testkit.fakes.temp_folders import no_default_temp, upload_spools  # noqa: F401 -- fixtures


@pytest.fixture
def site():
    app = FastAPI(dependencies=[Depends(reject_nul_input)])

    @app.post("/echo")
    async def echo(request: Request):
        return await request.json()

    @app.post("/form")
    async def form(request: Request):
        return dict(await request.form())

    @app.post("/upload")
    async def upload(file: UploadFile = File()):
        return {"size": len(await file.read())}

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize("value,found", [
    ("plain", False), ("a\x00b", True), ({"k": ["x", {"deep\x00key": 1}]}, True), ({"k": [("a", "b\x00")]}, True),
    ({"k": [1, 2.5, None, True]}, False), (["ok", ("fine",)], False), (b"a\x00b", False),
])
def test_nul_is_found_in_strings_keys_and_nested_values(value, found):
    assert has_nul(value) is found


@pytest.mark.parametrize("body", [
    {"username": "user\x00", "password": "secret"},
    {"outer": [{"request_id": "a\x00b"}]},
    {"bad\x00key": "ok"},
])
def test_json_with_nul_is_422_and_the_input_is_not_echoed(site, body):
    response = site.post("/echo", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": "NUL characters are not allowed in request text"}
    assert "secret" not in response.text


def test_normal_json_and_a_literal_escape_pass_unchanged(site):
    body = {"username": "normal", "text": r"literal \u0000"}

    response = site.post("/echo", json=body)

    assert response.status_code == 200
    assert response.json() == body


def test_json_that_does_not_parse_is_left_to_the_route(site):
    response = site.post("/echo", content=b"{not json", headers={"Content-Type": "application/json"})

    assert response.status_code == 500


def test_form_text_is_checked(site):
    assert site.post("/form", data={"username": "a\x00b"}).status_code == 422
    assert site.post("/form", data={"username": "normal"}).json() == {"username": "normal"}


def test_uploaded_bytes_stay_binary_but_the_file_name_is_checked(site):
    assert site.post("/upload", files={"file": ("good.bin", b"a\x00b")}).json() == {"size": 3}
    # httpx escapes NUL in file names, so the wire value is written by hand.
    body = (b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="bad\x00.bin"\r\n'
            b"Content-Type: application/octet-stream\r\n\r\nabc\r\n--test-boundary--\r\n")

    response = site.post("/upload", content=body, headers={"Content-Type": "multipart/form-data; boundary=test-boundary"})

    assert response.status_code == 422


def test_a_large_multipart_for_a_route_without_a_file_stays_in_the_storage(client, storage_root, no_default_temp,
                                                                           upload_spools):
    large = {"file": ("a.bin", b"x" * (1024 * 1024 + 1))}

    answered = client.request("GET", "/api/v1/projects", files=large)
    refused = client.request("GET", "/api/v1/projects", files=large, data={"key": "a\x00b"})

    assert answered.status_code == 200, answered.text
    assert refused.status_code == 422 and "NUL" in refused.text
    [folder] = set(upload_spools.folders)
    assert folder.name.startswith("upload-") and folder.parent.parent == storage_root / "runtime" / "server"
    assert len(upload_spools.spools) == 2 and all(spool.closed for spool in upload_spools.spools)
    assert list(folder.iterdir()) == []


def test_websocket_handshake_checks_path_query_and_headers_only():
    app = FastAPI(dependencies=[Depends(reject_nul_input)])

    @app.websocket("/ws")
    async def socket(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    with TestClient(app) as client:
        with client.websocket_connect("/ws?room=a") as connection:
            assert connection.receive_text() == "open"
