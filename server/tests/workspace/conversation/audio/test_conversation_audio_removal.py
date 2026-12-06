"""Message audio of a Flow: DELETE /flows/{flow_id}/message-audio/{audio_id}."""
from flowgate.workspace.conversation.media import audio
from testkit.seed import workspace_conversation as chats


def code(response):
    return response.json()["error"]["code"]


# ── DELETE /flows/{flow_id}/message-audio/{audio_id} ────────────────────────

def test_uploader_removes_unsent_audio(client, flow, conversation, admin_user):
    audio = chats.add_audio(conversation, admin_user)

    removed = client.delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")
    after = client.get(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}/content")

    assert removed.status_code == 200 and removed.json() == {"ok": True}
    assert after.status_code == 404


def test_removal_that_loses_a_race_with_linking_is_a_conflict_and_keeps_the_file(
        client, flow, conversation, admin_user, audio_lookup_race):
    stored = chats.add_audio(conversation, admin_user)
    doc = {"doc_id": conversation["doc_id"], "group_id": conversation["group_id"], "project_id": conversation["project_id"]}
    audio_lookup_race(lambda row: audio.link(doc, 1, admin_user["user_id"], row["audio_id"]))

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{stored['audio_id']}")

    assert response.status_code == 409 and code(response) == "message_audio_conflict"
    row = {"audio_id": stored["audio_id"], "project_id": conversation["project_id"], "flow_id": conversation["group_id"]}
    assert audio.file_path(row).is_file()


def test_audio_of_a_sent_turn_cannot_be_removed(client, flow, conversation, admin_user):
    audio, _ = chats.add_audio_turn(conversation, admin_user)

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"


def test_only_the_uploader_may_remove_unsent_audio(api_client, flow, conversation, admin_user, member):
    audio = chats.add_audio(conversation, admin_user)

    response = api_client(member).delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"


def test_removing_unknown_audio_is_refused(client, flow):
    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-audio/aud_{'0' * 32}")

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"


def test_viewer_may_not_remove_audio(api_client, flow, conversation, admin_user, viewer):
    audio = chats.add_audio(conversation, admin_user)

    response = api_client(viewer).delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 403 and code(response) == "message_audio_forbidden"


def test_person_without_a_role_on_the_project_may_not_remove_audio(api_client, flow, conversation, admin_user, outsider):
    audio = chats.add_audio(conversation, admin_user)

    response = api_client(outsider).delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 403


def test_removing_audio_without_credentials_is_refused(api_client, flow, conversation, admin_user):
    audio = chats.add_audio(conversation, admin_user)

    response = api_client().delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 401


def test_removing_audio_of_a_disposed_flow_is_refused(client, flow, conversation, admin_user):
    audio = chats.add_audio(conversation, admin_user)
    chats.dispose_flow(flow)

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-audio/{audio['audio_id']}")

    assert response.status_code == 409 and code(response) == "message_audio_forbidden"
