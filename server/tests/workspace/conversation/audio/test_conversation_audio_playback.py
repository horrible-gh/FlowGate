"""Message audio of a Flow: GET /flows/{flow_id}/message-audio/{audio_id}/content."""
from testkit import seed
from testkit.fakes.workspace_voice import WAV
from testkit.seed import workspace_conversation as chats

FILE = {"file": ("voice.wav", WAV, "audio/wav")}


def code(response):
    return response.json()["error"]["code"]


def upload(client, flow, **fields):
    return client.post(f"/api/v1/flows/{flow['group_id']}/message-audio", files=FILE, data=fields)


# ── GET /flows/{flow_id}/message-audio/{audio_id}/content ───────────────────

def test_uploader_plays_the_audio_back_with_safe_headers(client, flow, voice):
    voice.ready("fake-whisper", "base")
    audio = upload(client, flow).json()["audio"]

    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 200 and response.content == b"m4a"
    assert response.headers["content-type"] == "audio/mp4"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"


def test_other_member_plays_audio_that_is_part_of_a_turn(api_client, flow, conversation, admin_user, member):
    audio, _ = chats.add_audio_turn(conversation, admin_user, data=b"spoken-bytes")

    response = api_client(member).get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 200 and response.content == b"spoken-bytes"


def test_unsent_audio_belongs_to_its_uploader_alone(api_client, flow, conversation, admin_user, member):
    audio = chats.add_audio(conversation, admin_user)

    response = api_client(member).get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"


def test_audio_of_a_deleted_message_cannot_be_played(client, flow, conversation, admin_user):
    audio, sent = chats.add_audio_turn(conversation, admin_user)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/{sent['turn']['seq']}",
                 json={"expected_version": 1, "delete": True})

    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 404 and code(response) == "message_audio_not_found"


def test_unknown_audio_is_not_found(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/aud_{'0' * 32}/content")

    assert response.status_code == 404 and code(response) == "message_audio_not_found"


def test_audio_is_not_served_under_another_flow(client, project, conversation, admin_user):
    audio, _ = chats.add_audio_turn(conversation, admin_user)
    other_flow = seed.flows.create_flow(project)

    response = client.get(f"/api/v1/flows/{other_flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 404 and code(response) == "message_audio_not_found"


def test_person_without_a_role_on_the_project_may_not_play_audio(api_client, flow, conversation, admin_user, outsider):
    audio, _ = chats.add_audio_turn(conversation, admin_user)

    response = api_client(outsider).get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 403


def test_playing_audio_without_credentials_is_refused(api_client, flow, conversation, admin_user):
    audio, _ = chats.add_audio_turn(conversation, admin_user)

    response = api_client().get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert response.status_code == 401
