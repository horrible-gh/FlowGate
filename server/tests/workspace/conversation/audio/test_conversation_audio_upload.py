"""Message audio of a Flow: POST /flows/{flow_id}/message-audio."""
import pytest

from flowgate.delivery.gate import run_folders
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.fakes.workspace_voice import WAV, wav_bytes
from testkit.seed import workspace_conversation as chats

FILE = {"file": ("voice.wav", WAV, "audio/wav")}


def code(response):
    return response.json()["error"]["code"]


def upload(client, flow, **fields):
    return client.post(f"/api/v1/flows/{flow['group_id']}/message-audio", files=FILE, data=fields)


# ── POST /flows/{flow_id}/message-audio ─────────────────────────────────────

def test_upload_answers_the_transcript_and_the_playback_url(client, flow, voice):
    voice.ready("fake-whisper", "base")

    response = upload(client, flow)

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True and isinstance(body["elapsed_ms"], int)
    audio = body["audio"]
    assert audio["audio_id"].startswith("aud_") and len(audio["audio_id"]) == 36
    assert (audio["media_type"], audio["size"], audio["text"]) == ("audio/mp4", 3, voice.transcript)
    assert audio["url"].endswith(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")


def test_upload_keeps_every_temp_file_in_the_work_folder_of_the_flow(client, flow, voice, no_default_temp, made_run_folders):
    voice.ready("fake-whisper", "base")
    root = run_folders.tmp_root(flow["project_id"], flow["group_id"])

    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-audio",
                           files={"file": ("voice.wav", wav_bytes(40), "audio/wav")})

    assert response.status_code == 200, response.json()
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made_run_folders] == [
        (root, "upload"), (root, "voice"), (root, "voice")]
    assert list(root.iterdir()) == []


def test_upload_uses_the_model_named_in_the_form(client, flow, voice):
    voice.ready("fake-whisper", "base")
    voice.mark_installed("fake-whisper", "tiny")

    response = upload(client, flow, service="fake-whisper", model="tiny")

    assert response.status_code == 200
    assert voice.starts == [("fake-whisper", "tiny.bin")]


def test_project_member_may_upload(api_client, flow, member, voice):
    voice.ready("fake-whisper", "base")

    response = upload(api_client(member), flow)

    assert response.status_code == 200


def test_viewer_may_not_upload(api_client, flow, viewer, voice):
    voice.ready("fake-whisper", "base")

    response = upload(api_client(viewer), flow)

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"
    assert voice.transcriptions == []


def test_person_without_a_role_on_the_project_may_not_upload(api_client, flow, outsider, voice):
    voice.ready("fake-whisper", "base")

    response = upload(api_client(outsider), flow)

    assert response.status_code == 403


def test_upload_without_credentials_is_refused(api_client, flow, voice):
    voice.ready("fake-whisper", "base")

    response = upload(api_client(), flow)

    assert response.status_code == 401


def test_upload_to_an_unknown_flow_is_not_found(client, flow, voice):
    voice.ready("fake-whisper", "base")

    response = client.post(f"/api/v1/flows/{flow['group_id']}9/message-audio", files=FILE)

    assert response.status_code == 404


def test_upload_to_a_disposed_flow_is_refused(client, flow, voice):
    voice.ready("fake-whisper", "base")
    chats.dispose_flow(flow)

    response = upload(client, flow)

    assert response.status_code == 409 and code(response) == "message_audio_forbidden"


def test_upload_while_voice_is_off_is_refused(client, flow, voice):
    voice.mark_installed("fake-whisper", "base")
    voice.configure(default=("fake-whisper", "base"))

    response = upload(client, flow)

    assert response.status_code == 409 and code(response) == "voice_disabled"


def test_upload_without_an_installed_model_is_refused(client, flow, voice):
    voice.configure(enabled=True)

    response = upload(client, flow)

    assert response.status_code == 409 and code(response) == "voice_not_installed"


def test_upload_of_something_that_is_not_audio_is_refused(client, flow, voice):
    voice.ready("fake-whisper", "base")

    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-audio",
                           files={"file": ("a.txt", b"not audio at all", "text/plain")})

    assert response.status_code == 415 and code(response) == "voice_unsupported_format"


def test_upload_without_speech_is_refused(client, flow, voice):
    voice.ready("fake-whisper", "base")
    voice.transcript = "   "

    response = upload(client, flow)

    assert response.status_code == 422 and code(response) == "voice_empty_transcription"


@pytest.mark.parametrize("switch, value, status, error", [
    ("encode_fails", True, 422, "voice_conversion_failed"),
    ("decoded_seconds", 121, 422, "voice_duration_exceeded"),
    ("break_engine", None, 503, "voice_module_unavailable"),
])
def test_upload_reports_what_the_voice_module_found(client, flow, voice, switch, value, status, error):
    voice.ready("fake-whisper", "base")
    if value is None:
        getattr(voice, switch)()
    else:
        setattr(voice, switch, value)

    response = upload(client, flow)

    assert response.status_code == status and code(response) == error


def test_upload_without_a_file_part_is_a_validation_error(client, flow, voice):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-audio", data={"model": "base"})

    assert response.status_code == 422
