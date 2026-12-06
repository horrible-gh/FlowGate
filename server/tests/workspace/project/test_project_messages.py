"""Project messages: the document and chat message lists a project keeps."""
import pytest

from testkit import seed


def add_message(client, project_id, **fields):
    body = {"doc_type": "T", "message": "Remember the rollback plan", **fields}
    response = client.post(f"/api/v1/projects/{project_id}/messages", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def test_create_document_message_returns_the_wire_shape(client, project):
    created = add_message(client, project["project_id"], kind="sticky", sort_order=3)

    assert created["project_id"] == project["project_id"]
    assert created["doc_type"] == "T" and created["usage"] == "document"
    assert created["kind"] == "sticky" and created["sort_order"] == 3
    assert created["message"] == "Remember the rollback plan"


def test_create_chat_message_is_stored_for_every_type_and_needs_a_title(client, project):
    pid = project["project_id"]

    created = client.post(f"/api/v1/projects/{pid}/messages",
                          json={"usage": "chat", "message": "Greet the user", "title": "Greeting"})

    assert created.status_code == 201
    assert created.json()["doc_type"] == "*" and created.json()["usage"] == "chat"
    chat = client.get(f"/api/v1/projects/{pid}/messages", params={"usage": "chat"}).json()["data"]
    assert [row["title"] for row in chat] == ["Greeting"]


@pytest.mark.parametrize("payload", [
    {"message": "No type"},
    {"doc_type": "T", "message": "   "},
    {"doc_type": "T"},
    {"usage": "chat", "message": "No title"},
    {"usage": "chat", "message": "Long title", "title": "x" * 13},
    {"doc_type": "T", "message": "Bad kind", "kind": "forever"},
])
def test_create_message_with_invalid_input_is_refused(client, project, payload):
    response = client.post(f"/api/v1/projects/{project['project_id']}/messages", json=payload)

    assert response.status_code == 422


def test_list_messages_returns_the_requested_type_and_the_all_messages(client, project):
    pid = project["project_id"]
    add_message(client, pid, doc_type="T", message="For instructions")
    add_message(client, pid, doc_type="R", message="For requirements")
    add_message(client, pid, doc_type="*", message="For everything")

    everything = client.get(f"/api/v1/projects/{pid}/messages").json()["data"]
    dialog = client.get(f"/api/v1/projects/{pid}/messages", params={"doc_type": "T"}).json()["data"]

    assert {row["message"] for row in everything} == {"For instructions", "For requirements", "For everything"}
    assert {row["message"] for row in dialog} == {"For instructions", "For everything"}


def test_list_messages_with_an_unknown_usage_is_refused(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/messages", params={"usage": "voice"})

    assert response.status_code == 422


def test_patch_message_changes_only_the_given_fields(client, project):
    pid = project["project_id"]
    message_id = add_message(client, pid)["id"]

    response = client.patch(f"/api/v1/projects/{pid}/messages/{message_id}",
                            json={"message": "  Updated text  ", "sort_order": 9})

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "Updated text" and body["sort_order"] == 9 and body["doc_type"] == "T"


@pytest.mark.parametrize("payload", [
    {"message": None},
    {"message": "   "},
    {"doc_type": "  "},
    {"title": "x" * 13},
])
def test_patch_message_with_invalid_input_is_refused(client, project, payload):
    pid = project["project_id"]
    message_id = add_message(client, pid)["id"]

    response = client.patch(f"/api/v1/projects/{pid}/messages/{message_id}", json=payload)

    assert response.status_code == 422


def test_patch_message_of_another_project_is_not_found(client, admin_user, project):
    other = seed.projects.create_project(admin_user)
    message_id = add_message(client, other["project_id"])["id"]

    response = client.patch(f"/api/v1/projects/{project['project_id']}/messages/{message_id}",
                            json={"message": "Hijacked"})

    assert response.status_code == 404


def test_delete_message_removes_it_and_a_second_delete_is_not_found(client, project):
    pid = project["project_id"]
    message_id = add_message(client, pid)["id"]

    first = client.delete(f"/api/v1/projects/{pid}/messages/{message_id}")
    second = client.delete(f"/api/v1/projects/{pid}/messages/{message_id}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert client.get(f"/api/v1/projects/{pid}/messages").json()["data"] == []


def test_messages_are_refused_without_a_role_on_the_project(api_client, client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]
    message_id = add_message(client, pid)["id"]

    listed = outsider_client.get(f"/api/v1/projects/{pid}/messages")
    created = outsider_client.post(f"/api/v1/projects/{pid}/messages", json={"doc_type": "T", "message": "x"})
    patched = outsider_client.patch(f"/api/v1/projects/{pid}/messages/{message_id}", json={"message": "x"})
    deleted = outsider_client.delete(f"/api/v1/projects/{pid}/messages/{message_id}")

    assert [listed.status_code, created.status_code, patched.status_code, deleted.status_code] == [403] * 4
    assert len(client.get(f"/api/v1/projects/{pid}/messages").json()["data"]) == 1
