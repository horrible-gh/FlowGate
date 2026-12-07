"""Voice installs: POST /voice/installs refuses what it cannot start."""
import pytest

BASE = {"service": "fake-whisper", "model": "base"}


# ── POST /voice/installs: refusals ──────────────────────────────────────────

def test_install_for_an_ordinary_user_is_refused(worker_client, voice):
    response = worker_client.post("/api/v1/voice/installs", json=BASE)

    assert response.status_code == 403 and response.json()["error"]["code"] == "voice_admin_required"


def test_install_without_credentials_is_refused(api_client, voice):
    assert api_client().post("/api/v1/voice/installs", json=BASE).status_code == 401


@pytest.mark.parametrize("body", [{}, {"service": "fake-whisper"}, {**BASE, "reinstall": "yes"}, {**BASE, "reinstall": 1},
                                  {**BASE, "license": True}])
def test_install_with_a_malformed_body_is_rejected(client, voice, body):
    response = client.post("/api/v1/voice/installs", json=body)

    assert response.status_code == 422


@pytest.mark.parametrize("service, model, status, code", [
    ("nope", "base", 404, "voice_unknown_service"),
    ("fake-whisper", "nope", 404, "voice_unknown_model"),
    ("sherpa-onnx", "sensevoice-small-int8", 410, "voice_model_retired"),
    ("fake-elsewhere", "elsewhere-model", 422, "voice_platform_unsupported"),
])
def test_install_errors_have_their_own_codes(client, voice, service, model, status, code):
    response = client.post("/api/v1/voice/installs", json={"service": service, "model": model})

    assert response.status_code == status and response.json()["error"]["code"] == code


def test_installing_an_installed_model_is_a_conflict(client, voice):
    voice.mark_installed("fake-whisper", "base")

    response = client.post("/api/v1/voice/installs", json=BASE)

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_already_installed"


def test_reinstalling_a_model_that_is_not_installed_is_not_found(client, voice):
    response = client.post("/api/v1/voice/installs", json={**BASE, "reinstall": True})

    assert response.status_code == 404 and response.json()["error"]["code"] == "voice_not_installed"


def test_install_is_refused_while_a_live_stream_uses_the_service(client, voice):
    voice.ready("sherpa-onnx", "stream-ko")
    assert client.post("/api/v1/voice/streams", json={}).status_code == 200

    response = client.post("/api/v1/voice/installs", json={"service": "sherpa-onnx", "model": "stream-load"})

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_busy"


def test_install_is_refused_while_the_server_is_stopping(client, voice):
    voice.manager.shutdown()

    response = client.post("/api/v1/voice/installs", json=BASE)

    assert response.status_code == 503 and response.json()["error"]["code"] == "voice_stopping"
