"""Voice status, catalog, default model, on/off switch, restart and start-up."""
import pytest

BASE = {"service": "fake-whisper", "model": "base"}
TINY = {"service": "fake-whisper", "model": "tiny"}
RETIRED = {"service": "sherpa-onnx", "model": "sensevoice-small-int8"}


# ── GET /voice/status ───────────────────────────────────────────────────────

def test_status_without_models_is_not_installed(client, voice):
    response = client.get("/api/v1/voice/status")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "enabled": False, "state": "not_installed", "default": None,
                               "error": None, "can_manage": True, "retired": []}


def test_status_for_an_ordinary_user_does_not_offer_management(worker_client, voice):
    voice.mark_installed("fake-whisper", "base")

    response = worker_client.get("/api/v1/voice/status")

    assert response.status_code == 200
    assert response.json()["can_manage"] is False and response.json()["retired"] == []


def test_status_is_off_when_a_model_exists_but_voice_is_disabled(client, voice):
    voice.mark_installed("fake-whisper", "base")

    response = client.get("/api/v1/voice/status")

    assert response.json()["state"] == "off" and response.json()["enabled"] is False


def test_status_is_on_when_enabled_and_the_engine_answers(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.get("/api/v1/voice/status")

    assert response.json()["state"] == "on" and response.json()["enabled"] is True
    assert response.json()["default"] == BASE


def test_status_is_error_when_enabled_but_the_engine_does_not_answer(client, voice):
    voice.ready("fake-whisper", "base")
    voice.engine_healthy = False

    response = client.get("/api/v1/voice/status")

    assert response.json()["state"] == "error" and response.json()["enabled"] is False
    assert response.json()["error"]["code"] == "voice_module_unavailable"


def test_status_reports_a_stored_retired_default_and_does_not_activate_it(client, worker_client, voice):
    voice.configure(enabled=True, raw_default=RETIRED)

    admin, ordinary = client.get("/api/v1/voice/status"), worker_client.get("/api/v1/voice/status")

    assert admin.json()["enabled"] is False and admin.json()["default"] is None
    assert admin.json()["retired"] == [{**RETIRED, "name": "SenseVoiceSmall int8", "status": "retired",
                                         "installed": False, "was_default": True}]
    assert ordinary.json()["retired"] == []


def test_status_lists_retired_model_files_found_on_disk(client, voice):
    marker = voice.service_dir("sherpa-onnx") / "sensevoice-small-int8.installed.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")

    response = client.get("/api/v1/voice/status")

    assert [(row["model"], row["installed"], row["was_default"]) for row in response.json()["retired"]] == [
        ("sensevoice-small-int8", True, False)]


def test_status_and_catalog_without_credentials_are_refused(api_client, voice):
    assert api_client().get("/api/v1/voice/status").status_code == 401
    assert api_client().get("/api/v1/voice/catalog").status_code == 401


# ── GET /voice/catalog ──────────────────────────────────────────────────────

def test_catalog_for_an_administrator_lists_every_model_without_secrets(client, voice):
    response = client.get("/api/v1/voice/catalog")

    body = response.json()
    whisper = body["services"][0]
    assert response.status_code == 200 and body["ok"] is True
    # The service without a build for this server is left out entirely.
    assert [service["id"] for service in body["services"]] == ["fake-whisper", "sherpa-onnx"]
    assert [model["id"] for model in whisper["models"]] == ["base", "tiny", "pending"]
    assert not any({"url", "sha256", "filename", "self_test"} & set(model)
                   for service in body["services"] for model in service["models"])
    assert {part["component_type"] for part in whisper["components"]} == {"engine", "ffmpeg", "sample"}
    assert set(whisper["components"][0]) == {"filename", "component_type", "license", "license_url", "distribution", "url"}
    assert whisper["installed"] is False and whisper["models"][0]["installed"] is False


def test_catalog_for_an_ordinary_user_lists_installed_models_only(worker_client, voice):
    empty = worker_client.get("/api/v1/voice/catalog")
    voice.mark_installed("fake-whisper", "tiny")

    listed = worker_client.get("/api/v1/voice/catalog")

    assert empty.json()["services"] == []
    assert [(s["id"], [m["id"] for m in s["models"]]) for s in listed.json()["services"]] == [("fake-whisper", ["tiny"])]
    assert listed.json()["services"][0]["installed"] is True


def test_catalog_marks_the_default_model(client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = client.get("/api/v1/voice/catalog")

    models = {model["id"]: model for model in response.json()["services"][0]["models"]}
    assert (models["base"]["is_default"], models["tiny"]["is_default"]) == (True, False)
    assert (models["base"]["installed"], models["tiny"]["installed"], models["pending"]["installed"]) == (True, True, False)


# ── PUT /voice/default ──────────────────────────────────────────────────────

def test_default_selects_an_installed_model_and_restarts_the_running_engine(client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = client.put("/api/v1/voice/default", json=TINY)

    assert response.status_code == 200 and response.json()["default"] == TINY
    assert voice.config()["default"] == TINY and voice.starts == [("fake-whisper", "tiny.bin")]


def test_default_while_voice_is_off_only_stores_the_choice(client, voice):
    voice.mark_installed("fake-whisper", "base")

    response = client.put("/api/v1/voice/default", json=BASE)

    assert response.status_code == 200 and response.json()["enabled"] is False
    assert voice.config()["default"] == BASE and voice.starts == []


def test_default_for_an_ordinary_user_is_refused(worker_client, voice):
    voice.mark_installed("fake-whisper", "base")

    response = worker_client.put("/api/v1/voice/default", json=BASE)

    assert response.status_code == 403 and response.json()["error"]["code"] == "voice_admin_required"
    assert voice.config()["default"] is None


@pytest.mark.parametrize("body", [{}, {"service": "fake-whisper"}, {**BASE, "extra": 1}, {"service": 1, "model": "base"}])
def test_default_with_a_malformed_body_is_rejected(client, voice, body):
    response = client.put("/api/v1/voice/default", json=body)

    assert response.status_code == 422


@pytest.mark.parametrize("service, model, status, code", [
    ("nope", "base", 404, "voice_unknown_service"),
    ("fake-whisper", "nope", 404, "voice_unknown_model"),
    ("sherpa-onnx", "sensevoice-small-int8", 410, "voice_model_retired"),
    ("fake-whisper", "tiny", 409, "voice_not_installed"),
    ("fake-whisper", "pending", 422, "voice_default_restricted"),
])
def test_default_errors_have_their_own_codes(client, voice, service, model, status, code):
    response = client.put("/api/v1/voice/default", json={"service": service, "model": model})

    assert response.status_code == status and response.json()["error"]["code"] == code


# ── PUT /voice/enabled ──────────────────────────────────────────────────────

def test_enabling_starts_the_default_engine(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))

    response = client.put("/api/v1/voice/enabled", json={"enabled": True})

    assert response.status_code == 200 and response.json()["state"] == "on" and response.json()["enabled"] is True
    assert voice.starts == [("fake-whisper", "base.bin")] and voice.config()["enabled"] is True


def test_disabling_stops_the_engine_and_ends_live_streams(client, voice):
    voice.ready("sherpa-onnx", "stream-ko")
    assert client.post("/api/v1/voice/streams", json={}).status_code == 200

    response = client.put("/api/v1/voice/enabled", json={"enabled": False})

    assert response.status_code == 200 and response.json()["state"] == "off"
    assert voice.stops == 1 and voice.stream_runtimes[0].stopped is True and voice.config()["enabled"] is False


def test_enabled_for_an_ordinary_user_is_refused(worker_client, voice):
    response = worker_client.put("/api/v1/voice/enabled", json={"enabled": True})

    assert response.status_code == 403 and response.json()["error"]["code"] == "voice_admin_required"


@pytest.mark.parametrize("body", [{}, {"enabled": "yes"}, {"enabled": 1}, {"enabled": True, "extra": 1}])
def test_enabled_with_a_malformed_body_is_rejected(client, voice, body):
    response = client.put("/api/v1/voice/enabled", json=body)

    assert response.status_code == 422


def test_enabling_without_a_default_model_is_refused(client, voice):
    response = client.put("/api/v1/voice/enabled", json={"enabled": True})

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_not_installed"


def test_enabling_keeps_voice_off_when_the_engine_does_not_start(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))
    voice.fail_start()

    response = client.put("/api/v1/voice/enabled", json={"enabled": True})

    assert response.status_code == 503 and response.json()["error"]["code"] == "voice_module_unavailable"
    assert voice.config()["enabled"] is False


# ── POST /voice/restart ─────────────────────────────────────────────────────

def test_restart_stops_and_starts_the_engine_again_when_voice_is_on(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/restart")

    assert response.status_code == 200 and response.json()["state"] == "on"
    assert voice.stops == 1 and voice.starts == [("fake-whisper", "base.bin")]


def test_restart_leaves_voice_off_when_it_was_off(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))

    response = client.post("/api/v1/voice/restart")

    assert response.status_code == 200 and response.json()["state"] == "off" and voice.starts == []


def test_restart_for_an_ordinary_user_is_refused(worker_client, voice):
    response = worker_client.post("/api/v1/voice/restart")

    assert response.status_code == 403 and response.json()["error"]["code"] == "voice_admin_required"


def test_restart_without_a_default_model_while_on_is_refused(client, voice):
    voice.configure(enabled=True)

    response = client.post("/api/v1/voice/restart")

    assert response.status_code == 409 and response.json()["error"]["code"] == "voice_not_installed"


# ── server start-up ─────────────────────────────────────────────────────────

def test_startup_switches_voice_back_on_and_removes_legacy_samples(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(enabled=True, default=("fake-whisper", "base"))
    sample = voice.service_dir("vosk") / "korean-sample.wav"
    sample.parent.mkdir(parents=True)
    sample.write_bytes(b"old sample")

    voice.manager.startup()

    response = client.get("/api/v1/voice/status")
    assert response.json()["state"] == "on" and not sample.exists()


def test_startup_failure_is_shown_as_a_voice_error(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(enabled=True, default=("fake-whisper", "base"))
    voice.fail_start()

    voice.manager.startup()

    response = client.get("/api/v1/voice/status")
    assert response.json()["state"] == "error" and response.json()["error"]["code"] == "voice_module_unavailable"
