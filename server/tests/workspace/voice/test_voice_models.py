"""Removing an installed model: DELETE /voice/services/{service}/models/{model}."""
import pytest

from testkit import wait

RETIRED_ARCHIVE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2"


def test_removing_one_model_keeps_the_service_and_its_other_models(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")
    cached = voice.root / "downloads" / "fake-whisper" / "base.bin"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"cached download")

    response = client.delete("/api/v1/voice/services/fake-whisper/models/base")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "service_removed": False, "voice_disabled": False}
    assert not voice.model_file("fake-whisper", "base").exists() and not cached.exists()
    assert not (voice.service_dir("fake-whisper") / "base.installed.json").exists()
    assert voice.model_file("fake-whisper", "tiny").exists()


def test_removing_the_last_model_removes_the_service_and_its_download_cache(client, voice):
    voice.mark_installed("fake-whisper", "base")
    partial = voice.root / "downloads" / "fake-whisper" / "other.bin.part"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"partial")

    response = client.delete("/api/v1/voice/services/fake-whisper/models/base")

    assert response.status_code == 200 and response.json()["service_removed"] is True
    assert not voice.service_dir("fake-whisper").exists() and not partial.parent.exists()


def test_removing_the_default_model_switches_voice_off(client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = client.delete("/api/v1/voice/services/fake-whisper/models/base")

    assert response.status_code == 200 and response.json()["voice_disabled"] is True
    assert voice.config() == {"enabled": False, "default": None}
    assert voice.runtime.alive is False and voice.starts == []


def test_removing_another_model_while_voice_is_on_restarts_the_engine(client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = client.delete("/api/v1/voice/services/fake-whisper/models/tiny")

    assert response.status_code == 200 and response.json()["voice_disabled"] is False
    assert voice.stops == 1 and voice.starts == [("fake-whisper", "base.bin")]


def test_removing_a_model_is_refused_for_an_ordinary_user_and_without_credentials(worker_client, api_client, voice):
    voice.mark_installed("fake-whisper", "base")

    refused = worker_client.delete("/api/v1/voice/services/fake-whisper/models/base")

    assert refused.status_code == 403 and refused.json()["error"]["code"] == "voice_admin_required"
    assert api_client().delete("/api/v1/voice/services/fake-whisper/models/base").status_code == 401
    assert voice.model_file("fake-whisper", "base").exists()


@pytest.mark.parametrize("service, model, status, code", [
    ("nope", "base", 404, "voice_unknown_service"),
    ("fake-whisper", "nope", 404, "voice_unknown_model"),
    ("sherpa-onnx", "sensevoice-small-int8", 410, "voice_model_retired"),
    ("fake-whisper", "tiny", 404, "voice_not_installed"),
])
def test_removal_errors_have_their_own_codes(client, voice, service, model, status, code):
    response = client.delete(f"/api/v1/voice/services/{service}/models/{model}")

    assert response.status_code == status and response.json()["error"]["code"] == code


def test_a_model_that_is_being_installed_cannot_be_removed(client, voice):
    voice.hold_downloads()
    install_id = client.post("/api/v1/voice/installs", json={"service": "fake-whisper", "model": "base"}).json()["install_id"]
    wait.until(lambda: voice.requests, message="the download did not start")

    response = client.delete("/api/v1/voice/services/fake-whisper/models/base")
    voice.release_downloads()
    voice.finish(client, install_id)

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_install_in_progress"


def test_a_service_with_a_live_stream_cannot_be_removed(client, voice):
    voice.ready("sherpa-onnx", "stream-ko")
    assert client.post("/api/v1/voice/streams", json={}).status_code == 200

    response = client.delete("/api/v1/voice/services/sherpa-onnx/models/stream-ko")

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_busy"
    assert voice.model_file("sherpa-onnx", "stream-ko").exists()


def test_removing_the_last_model_keeps_the_files_of_a_retired_model(client, voice):
    voice.mark_installed("sherpa-onnx", "stream-ko")
    service = voice.service_dir("sherpa-onnx")
    retired = [service / "sensevoice-small-int8.installed.json", service / "models" / "sensevoice-small-int8" / "weights.bin",
               voice.root / "downloads" / "sherpa-onnx" / RETIRED_ARCHIVE]
    for path in retired:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"user file")

    response = client.delete("/api/v1/voice/services/sherpa-onnx/models/stream-ko")

    listed = client.get("/api/v1/voice/status")
    assert response.status_code == 200 and response.json()["service_removed"] is True
    assert all(path.exists() for path in retired)
    assert not (service / "ffmpeg").exists() and not voice.model_file("sherpa-onnx", "stream-ko").exists()
    assert [(row["model"], row["installed"]) for row in listed.json()["retired"]] == [("sensevoice-small-int8", True)]
