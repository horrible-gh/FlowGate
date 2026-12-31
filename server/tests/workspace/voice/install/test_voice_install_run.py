"""Voice installs: POST /voice/installs runs an install and a reinstall to the end."""
import pytest

from flowgate.infra.storage import temp_root
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture

BASE = {"service": "fake-whisper", "model": "base"}


# ── POST /voice/installs: the install itself ────────────────────────────────

def test_install_downloads_verifies_tests_and_activates_the_first_model(client, voice):
    response = client.post("/api/v1/voice/installs", json=BASE)
    job = voice.finish(client, response.json()["install_id"])

    service = voice.service_dir("fake-whisper")
    assert response.status_code == 202 and response.json()["install_id"].startswith("vi_")
    assert (job["step"], job["done"], job["error"]) == ("complete", True, None)
    assert job["received_bytes"] == job["total_bytes"] > 0
    assert (service / "models" / "base.bin").read_bytes() == b"base-model" and (service / "base.installed.json").is_file()
    assert (service / "bin" / "engine-server").is_file() and not (service / "docs").exists()   # unused_paths are skipped
    assert (service / "jfk.wav").is_file() and (service / "ffmpeg").is_file()
    assert voice.config() == {"enabled": True, "default": BASE}
    assert voice.starts == [("fake-whisper", "base.bin")] and voice.transcriptions == ["jfk.wav"]


def test_installing_a_second_model_keeps_the_default(client, voice):
    voice.install(client, "fake-whisper", "base")

    job = voice.install(client, "fake-whisper", "tiny")

    assert job["step"] == "complete" and voice.model_file("fake-whisper", "tiny").read_bytes() == b"tiny-model"
    assert voice.config()["default"] == BASE


def test_installing_a_model_that_cannot_be_default_leaves_voice_off(client, voice):
    job = voice.install(client, "fake-whisper", "pending")

    assert job["step"] == "complete" and voice.config() == {"enabled": False, "default": None}
    assert voice.starts == []


def test_installing_an_archive_model_runs_its_own_self_test(client, voice, no_default_temp):
    job = voice.install(client, "sherpa-onnx", "stream-ko")

    model = voice.model_file("sherpa-onnx", "stream-ko")
    assert job["step"] == "complete" and (model / "check.wav").is_file() and (model / "weights.bin").is_file()
    assert voice.transcriptions == ["decoded.wav"]
    assert voice.config()["default"] == {"service": "sherpa-onnx", "model": "stream-ko"}
    assert list(temp_root.run_root().iterdir()) == []


def test_installing_a_load_only_model_checks_that_the_engine_loads(client, voice):
    job = voice.install(client, "sherpa-onnx", "stream-load")

    assert job["step"] == "complete" and voice.transcriptions == [] and len(voice.trial_starts) == 1


def test_install_whose_self_test_fails_publishes_nothing(client, voice):
    voice.transcript = "silence"

    job = voice.install(client, "fake-whisper", "base")

    assert (job["step"], job["error"]["code"]) == ("error", "voice_self_test_failed")
    assert not (voice.service_dir("fake-whisper") / "base.installed.json").exists()
    assert not (voice.root / "staging" / job["install_id"]).exists() and voice.config()["default"] is None


@pytest.mark.parametrize("damage, code", [("mismatch", "voice_sha256_mismatch"), ("oversize", "voice_download_size_mismatch")])
def test_install_with_a_damaged_download_publishes_nothing(client, voice, damage, code):
    url = voice.spec("fake-whisper", "base")["url"]
    voice.corrupt[url] = b"x" * len(voice.served[url]) if damage == "mismatch" else voice.served[url] + b"!"

    job = voice.install(client, "fake-whisper", "base")

    assert (job["step"], job["error"]["code"]) == ("error", code)
    assert not voice.model_file("fake-whisper", "base").exists()
    assert not (voice.root / "downloads" / "fake-whisper" / "base.bin").exists()


def test_install_without_network_fails_with_a_generic_error(client, voice):
    voice.network_down = True

    job = voice.install(client, "fake-whisper", "base")

    assert (job["step"], job["error"]["code"]) == ("error", "voice_install_failed")
    assert job["error"]["message"] == "Installation failed: URLError"


def test_install_whose_engine_does_not_start_keeps_the_model_and_shows_an_error(client, voice):
    voice.fail_start()

    job = voice.install(client, "fake-whisper", "base")

    response = client.get("/api/v1/voice/status")
    assert (job["step"], job["error"]["code"]) == ("error", "voice_module_unavailable")
    assert (voice.service_dir("fake-whisper") / "base.installed.json").is_file()
    assert response.json()["state"] == "error" and response.json()["error"]["code"] == "voice_module_unavailable"

# ── reinstall ───────────────────────────────────────────────────────────────

def test_reinstall_overwrites_the_installed_files_and_keeps_the_settings(client, voice):
    first = voice.install(client, "fake-whisper", "base")
    path = voice.model_file("fake-whisper", "base")
    path.write_bytes(b"damaged")

    job = voice.install(client, "fake-whisper", "base", reinstall=True)

    assert (job["step"], job["reinstall"]) == ("complete", True)
    assert path.read_bytes() == b"base-model" and voice.config() == {"enabled": True, "default": BASE}
    assert not (voice.root / "backup" / job["install_id"]).exists() and job["install_id"] != first["install_id"]


def test_failed_reinstall_puts_the_previous_files_back(client, voice):
    voice.install(client, "fake-whisper", "base")
    path = voice.model_file("fake-whisper", "base")
    path.write_bytes(b"damaged")
    voice.fail_start()

    job = voice.install(client, "fake-whisper", "base", reinstall=True)

    assert (job["step"], job["error"]["code"]) == ("error", "voice_module_unavailable")
    assert path.read_bytes() == b"damaged" and not (voice.root / "backup" / job["install_id"]).exists()
