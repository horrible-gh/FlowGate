"""Transcription: POST /voice/transcriptions, POST /voice/test and the audio conversion step."""
from pathlib import Path

import pytest

from flowgate.workspace.voice import preferences
from flowgate.workspace.voice.errors import VoiceError
from flowgate.workspace.voice.runtime import MAX_AUDIO_BYTES, convert
from flowgate.workspace.voice.sherpa_runtime import SherpaRuntime, library_name
from flowgate.delivery.gate import run_folders
from flowgate.infra.storage import temp_root
from testkit import seed
from testkit.fakes.temp_folders import failing_sherpa_launch, made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.fakes.workspace_voice import WAV, wav_bytes

FILE = {"file": ("voice.wav", WAV, "audio/wav")}
TINY = {"voice_service": "fake-whisper", "voice_model": "tiny"}


def code(response):
    return response.json()["error"]["code"]


# ── POST /voice/transcriptions ──────────────────────────────────────────────

def test_transcription_returns_the_text_of_the_default_model(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files=FILE)

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True and body["text"] == voice.transcript
    assert (body["service"], body["model"]) == ("fake-whisper", "base") and isinstance(body["elapsed_ms"], int)
    assert voice.starts == [("fake-whisper", "base.bin")] and voice.transcriptions == ["decoded.wav"]


def test_transcription_uses_the_model_named_in_the_request(client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = client.post("/api/v1/voice/transcriptions", files=FILE, data={"service": "fake-whisper", "model": "tiny"})

    assert response.status_code == 200 and response.json()["model"] == "tiny"
    assert voice.starts == [("fake-whisper", "tiny.bin")]


def test_transcription_uses_the_users_saved_model_choice(worker_client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")
    preferences.save(worker_client.user["user_id"], TINY)

    response = worker_client.post("/api/v1/voice/transcriptions", files=FILE)

    assert response.status_code == 200 and response.json()["model"] == "tiny"


def test_transcription_falls_back_to_the_default_when_the_saved_choice_was_removed(client, worker_client, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")
    preferences.save(worker_client.user["user_id"], TINY)
    assert client.delete("/api/v1/voice/services/fake-whisper/models/tiny").status_code == 200

    response = worker_client.post("/api/v1/voice/transcriptions", files=FILE)

    assert response.status_code == 200 and response.json()["model"] == "base"


def test_transcription_while_voice_is_off_is_refused_before_the_audio_is_read(client, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))

    response = client.post("/api/v1/voice/transcriptions", files={"file": ("a.wav", b"not audio", "audio/wav")})

    assert response.status_code == 409 and code(response) == "voice_disabled"


def test_transcription_without_a_default_model_is_refused(client, voice):
    voice.configure(enabled=True)

    response = client.post("/api/v1/voice/transcriptions", files=FILE)

    assert response.status_code == 409 and code(response) == "voice_not_installed"


def test_transcription_without_credentials_is_refused(api_client, voice):
    assert api_client().post("/api/v1/voice/transcriptions", files=FILE).status_code == 401


def test_transcription_without_a_file_is_rejected(client, voice):
    response = client.post("/api/v1/voice/transcriptions", data={"service": "fake-whisper"})

    assert response.status_code == 422


@pytest.mark.parametrize("fields, status, error", [
    ({"service": "fake-whisper"}, 422, "voice_invalid_selection"),
    ({"service": "nope", "model": "base"}, 404, "voice_unknown_service"),
    ({"service": "fake-whisper", "model": "tiny"}, 409, "voice_not_installed"),
    ({"service": "sherpa-onnx", "model": "sensevoice-small-int8"}, 410, "voice_model_retired"),
])
def test_transcription_selection_errors_have_their_own_codes(client, voice, fields, status, error):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files=FILE, data=fields)

    assert response.status_code == status and code(response) == error


def test_transcription_of_an_empty_file_is_refused(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files={"file": ("a.wav", b"", "audio/wav")})

    assert response.status_code == 413 and code(response) == "voice_audio_too_large"


def test_transcription_of_something_that_is_not_audio_is_refused(client, voice):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files={"file": ("a.txt", b"not audio at all", "text/plain")})

    assert response.status_code == 415 and code(response) == "voice_unsupported_format"
    assert voice.commands == []


@pytest.mark.parametrize("data", [WAV, bytes.fromhex("1a45dfa3") + b"\0" * 8, b"\0\0\0\x18ftypM4A ", b"ID3\x04\0\0\0",
                                  b"\xff\xfb\x90\0"], ids=["wav", "webm", "m4a", "mp3-tag", "mp3-frame"])
def test_transcription_accepts_every_supported_container(client, voice, data):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files={"file": ("a.bin", data, "application/octet-stream")})

    assert response.status_code == 200


@pytest.mark.parametrize("switch, value, status, error", [
    ("convert_fails", True, 415, "voice_unsupported_format"),
    ("decoded_seconds", 0, 415, "voice_unsupported_format"),
    ("decoded_seconds", 121, 422, "voice_duration_exceeded"),
    ("convert_times_out", True, 422, "voice_conversion_timeout"),
])
def test_transcription_reports_what_the_conversion_found(client, voice, switch, value, status, error):
    voice.ready("fake-whisper", "base")
    setattr(voice, switch, value)

    response = client.post("/api/v1/voice/transcriptions", files=FILE)

    assert response.status_code == status and code(response) == error


def test_transcription_reports_an_engine_that_fails(client, voice):
    voice.ready("fake-whisper", "base")
    voice.break_engine()

    response = client.post("/api/v1/voice/transcriptions", files=FILE)

    assert response.status_code == 503 and code(response) == "voice_module_unavailable"


@pytest.fixture
def flow(admin_user, storage_root):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


def test_transcription_for_a_flow_keeps_the_audio_in_its_work_folder(client, voice, flow, no_default_temp, made_run_folders):
    voice.ready("fake-whisper", "base")
    root = run_folders.tmp_root(flow["project_id"], flow["group_id"])

    response = client.post("/api/v1/voice/transcriptions", params={"flow_id": flow["group_id"]},
                           files={"file": ("voice.wav", wav_bytes(40), "audio/wav")})

    assert response.status_code == 200 and response.json()["text"] == voice.transcript
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made_run_folders] == [(root, "upload"), (root, "voice")]
    assert voice.commands[0][-1] == str(made_run_folders[1] / "decoded.wav") and list(root.iterdir()) == []


def test_transcription_without_a_flow_keeps_the_audio_in_the_temp_folders_of_the_storage(client, voice, storage_root,
                                                                                        no_default_temp,
                                                                                        made_run_folders):
    voice.ready("fake-whisper", "base")

    response = client.post("/api/v1/voice/transcriptions", files=FILE)

    owner = temp_root.run_root()
    assert response.status_code == 200 and made_run_folders == []
    decoded = Path(voice.commands[0][-1])
    assert decoded.parent.parent == owner and owner.parent == storage_root / "runtime" / "server"
    assert decoded.parent.name.startswith("voice-") and list(owner.iterdir()) == []


def test_transcription_for_a_flow_is_refused_as_its_audio_upload_is(client, api_client, voice, flow):
    voice.ready("fake-whisper", "base")
    viewer = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_viewer"}])

    refused = api_client(viewer).post("/api/v1/voice/transcriptions", params={"flow_id": flow["group_id"]}, files=FILE)
    unknown = client.post("/api/v1/voice/transcriptions", params={"flow_id": flow["group_id"] + "9"}, files=FILE)

    assert refused.status_code == 403 and code(refused) == "message_audio_forbidden"
    assert unknown.status_code == 404 and voice.transcriptions == []


# ── POST /voice/test ────────────────────────────────────────────────────────

def test_the_administrator_can_test_a_model_while_voice_is_off(client, voice, no_default_temp):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))

    response = client.post("/api/v1/voice/test", files=FILE)

    assert response.status_code == 200 and response.json()["text"] == voice.transcript


def test_testing_for_an_ordinary_user_or_without_credentials_is_refused(worker_client, api_client, voice):
    refused = worker_client.post("/api/v1/voice/test", files=FILE)

    assert refused.status_code == 403 and code(refused) == "voice_admin_required"
    assert api_client().post("/api/v1/voice/test", files=FILE).status_code == 401


def test_testing_without_a_file_is_rejected(client, voice):
    response = client.post("/api/v1/voice/test", data={"service": "fake-whisper", "model": "base"})

    assert response.status_code == 422


def test_testing_a_model_that_is_not_installed_is_refused(client, voice):
    response = client.post("/api/v1/voice/test", files=FILE, data={"service": "fake-whisper", "model": "tiny"})

    assert response.status_code == 409 and code(response) == "voice_not_installed"


# ── sherpa worker diagnostics ───────────────────────────────────────────────

@pytest.mark.parametrize("blocked", [False, True], ids=["worker-fails", "no-temp-folder"])
def test_the_sherpa_diagnostics_file_never_uses_the_default_temp_folder(store, storage_root, tmp_path, blocked,
                                                                        no_default_temp):
    service = tmp_path / "service"
    service.mkdir()
    (service / library_name("sherpa-onnx")).write_bytes(b"not a library")
    if blocked:
        (storage_root / "runtime").write_text("a file in the way")
    runtime = SherpaRuntime()

    with pytest.raises(VoiceError) as caught:
        runtime.start(service, tmp_path / "model")

    assert caught.value.code == "voice_module_unavailable" and runtime.diagnostics is None
    assert blocked or list(temp_root.run_root().iterdir()) == []


@pytest.mark.parametrize("step, error", [("diagnostics", VoiceError), ("process", OSError)])
def test_a_sherpa_start_that_cannot_launch_leaves_nothing_behind(store, storage_root, tmp_path, step, error,
                                                                 failing_sherpa_launch):
    service = tmp_path / "service"
    service.mkdir()
    (service / library_name("sherpa-onnx")).write_bytes(b"not a library")
    failing_sherpa_launch(step)
    runtime = SherpaRuntime()

    with pytest.raises(error):
        runtime.start(service, tmp_path / "model")

    assert runtime.diagnostics is None and runtime.diagnostics_folder is None and runtime.process is None
    assert list(temp_root.run_root().iterdir()) == []


# ── convert ─────────────────────────────────────────────────────────────────

def test_convert_can_produce_m4a_audio(voice, tmp_path):
    voice.mark_installed("fake-whisper", "base")

    target = convert(voice.service_dir("fake-whisper"), WAV, tmp_path, m4a=True)

    assert target == tmp_path / "audio.m4a" and target.read_bytes() == b"m4a"
    assert any("aac" in command for command in voice.commands)


def test_convert_reports_an_m4a_encoder_that_fails(voice, tmp_path):
    voice.mark_installed("fake-whisper", "base")
    voice.encode_fails = True

    with pytest.raises(VoiceError) as caught:
        convert(voice.service_dir("fake-whisper"), WAV, tmp_path, m4a=True)

    assert (caught.value.code, caught.value.status_code) == ("voice_conversion_failed", 422)


def test_convert_refuses_audio_over_the_size_limit(voice, tmp_path):
    with pytest.raises(VoiceError) as caught:
        convert(voice.service_dir("fake-whisper"), b"RIFF" + b"\0" * MAX_AUDIO_BYTES, tmp_path)

    assert (caught.value.code, caught.value.status_code) == ("voice_audio_too_large", 413)


def test_convert_without_an_installed_ffmpeg_is_refused(voice, tmp_path):
    voice.service_dir("fake-whisper").mkdir(parents=True)

    with pytest.raises(VoiceError) as caught:
        convert(voice.service_dir("fake-whisper"), WAV, tmp_path)

    assert (caught.value.code, caught.value.status_code) == ("voice_not_installed", 409)
