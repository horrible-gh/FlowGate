"""A chat token reads what the user who called the chat may read; writes stay on its own conversation and Flow."""
from testkit import seed
from testkit.seed import workspace_conversation as chats


def _participants(doc_id):
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store

    return sorted((row["participant_key"], row.get("last_read_seq")) for row in turn_store.list_participants(doc_id))


def _card_token(flow, document, user):
    from flowgate.account.identity.tokens import service

    return service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="edit",
                         doc_ref=document["doc_id"], issued_to=user["user_id"])


def test_chat_token_reads_a_document_of_another_flow(worker_client, project, admin_user):
    other_flow = seed.flows.create_flow(project)
    document = seed.documents.create_document(other_flow, admin_user, type_code="T", title="Other instruction")

    for path in ("", "/path", "/reviews", "/relations"):
        response = worker_client.get(f"/api/v1/document/{document['doc_id']}{path}")
        assert response.status_code == 200, (path, response.json())


def test_chat_token_reads_another_conversation_without_changing_it(worker_client, project, admin_user):
    other_flow = seed.flows.create_flow(project)
    other = seed.conversations.create_conversation(other_flow, admin_user, title="Other chat")
    chats.add_user_turn(other, admin_user, "first")
    chats.add_user_turn(other, admin_user, "second")
    before = _participants(other["doc_id"])

    first = worker_client.get(f"/api/v1/conversation/{other['doc_id']}/turns")
    again = worker_client.get(f"/api/v1/conversation/{other['doc_id']}/turns")

    assert first.status_code == 200 and again.status_code == 200
    assert [t["seq"] for t in first.json()["turns"]] == [1, 2]
    assert [t["seq"] for t in again.json()["turns"]] == [1, 2]
    assert _participants(other["doc_id"]) == before


def test_chat_token_may_not_append_to_another_conversation(worker_client, chat_token, flow, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user, title="Other chat")

    response = worker_client.post(f"/api/v1/conversation/{other['doc_id']}/turn",
                                  json={"body": "hello", "idempotency_key": chat_token["token_id"]})

    assert response.status_code == 403


def test_chat_token_may_not_copy_an_attachment_of_another_flow(worker_client, project, admin_user):
    other_flow = seed.flows.create_flow(project)
    document = seed.documents.create_document(other_flow, admin_user, type_code="T")

    response = worker_client.post(f"/api/v1/document/{document['doc_id']}/attachments/a.txt/copy",
                                  json={"target_path": "a.txt"})

    assert response.status_code == 403


def test_chat_token_of_a_member_reads_only_projects_the_member_reads(api_client, project, member, admin_user):
    own_flow = seed.flows.create_flow(project)
    own_document = seed.documents.create_document(own_flow, admin_user, type_code="T")
    foreign_project = seed.projects.create_project(admin_user)
    foreign_flow = seed.flows.create_flow(foreign_project)
    foreign_document = seed.documents.create_document(foreign_flow, admin_user, type_code="T")
    foreign_chat = seed.conversations.create_conversation(foreign_flow, admin_user, title="Foreign chat")
    conversation = seed.conversations.create_conversation(seed.flows.create_flow(project), member, title="Mine")
    client = api_client(token=chats.chat_token(conversation, member)["raw_token"])

    assert client.get(f"/api/v1/document/{own_document['doc_id']}/path").status_code == 200
    assert client.get(f"/api/v1/document/{foreign_document['doc_id']}/path").status_code == 403
    assert client.get(f"/api/v1/conversation/{foreign_chat['doc_id']}/turns").status_code == 403
    listed = client.get("/api/v1/list/projects").json()
    assert [item["project_id"] for item in listed["items"]] == [project["project_id"]]


def test_chat_token_of_a_member_reads_a_second_project_the_member_reads(api_client, project, admin_user):
    second_project = seed.projects.create_project(admin_user)
    second_flow = seed.flows.create_flow(second_project)
    second_document = seed.documents.create_document(second_flow, admin_user, type_code="T", title="Second instruction")
    second_chat = seed.conversations.create_conversation(second_flow, admin_user, title="Second project chat")
    chats.add_user_turn(second_chat, admin_user, "from the second project")
    person = seed.users.create_user(project_roles=[
        {"project_id": project["project_id"], "role_id": "role_developer"},
        {"project_id": second_project["project_id"], "role_id": "role_viewer"},
    ])
    conversation = seed.conversations.create_conversation(seed.flows.create_flow(project), person, title="Mine")
    token = chats.chat_token(conversation, person)
    client = api_client(token=token["raw_token"])
    before = _participants(second_chat["doc_id"])

    for path in ("", "/path"):
        response = client.get(f"/api/v1/document/{second_document['doc_id']}{path}")
        assert response.status_code == 200, (path, response.json())
    turns = client.get(f"/api/v1/conversation/{second_chat['doc_id']}/turns")
    assert turns.status_code == 200, turns.json()
    assert [t["body"] for t in turns.json()["turns"]] == ["from the second project"]
    assert _participants(second_chat["doc_id"]) == before
    listed = client.get("/api/v1/list/projects").json()
    assert {item["project_id"] for item in listed["items"]} == {project["project_id"], second_project["project_id"]}
    # Writes stay on the token's own conversation and project.
    refused = client.post(f"/api/v1/conversation/{second_chat['doc_id']}/turn",
                          json={"body": "hello", "idempotency_key": token["token_id"]})
    assert refused.status_code == 403
    assert _participants(second_chat["doc_id"]) == before


def _handler_read_status(doc_id, raw_token):
    """The status the read routes' own judgment (``_authenticate_read``) gives, apart from the access boundary."""
    from flowgate.workspace.conversation.turns import routes

    _token, _doc, failure = routes._authenticate_read(doc_id, raw_token)
    return 200 if failure is None else failure.status_code


def test_chat_token_of_a_caller_without_read_permission_may_not_read_its_own_conversation(api_client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "hello")
    image, _ = chats.add_image_turn(conversation, admin_user)
    outsider = seed.users.create_user()
    raw = chats.chat_token(conversation, outsider)["raw_token"]
    client = api_client(token=raw)

    assert client.get(f"/api/v1/conversation/{conversation['doc_id']}/turns").status_code == 403
    assert client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content").status_code == 403
    assert _handler_read_status(conversation["doc_id"], raw) == 403


def test_chat_token_stops_reading_its_own_conversation_once_the_caller_is_inactive(api_client, client, project, admin_user):
    person = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_developer"}])
    conversation = seed.conversations.create_conversation(seed.flows.create_flow(project), person, title="Mine")
    chats.add_user_turn(conversation, person, "hello")
    image, _ = chats.add_image_turn(conversation, person)
    raw = chats.chat_token(conversation, person)["raw_token"]
    worker = api_client(token=raw)
    turns_url = f"/api/v1/conversation/{conversation['doc_id']}/turns"
    image_url = f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content"
    assert worker.get(turns_url).status_code == 200
    assert worker.get(image_url).status_code == 200
    assert _handler_read_status(conversation["doc_id"], raw) == 200

    assert client.patch(f"/api/v1/users/{person['user_id']}", json={"is_active": 0}).status_code == 200

    # The access boundary answers first (401 User account is inactive); the route's own judgment refuses too.
    assert worker.get(turns_url).status_code == 401
    assert worker.get(image_url).status_code == 401
    assert _handler_read_status(conversation["doc_id"], raw) == 403


def _conversation_state(doc_id):
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store

    return (turn_store.migration_state(doc_id), turn_store.count_turns(doc_id), _participants(doc_id))


def test_reading_another_legacy_conversation_leaves_it_unmigrated(worker_client, project, admin_user):
    from flowgate.workspace.conversation.repository import conversation_turns as turn_store

    other = seed.conversations.create_conversation(seed.flows.create_flow(project), admin_user, title="Legacy chat")
    chats.write_legacy_markdown(other, [
        {"speaker": "user", "ts": "2026-01-01T09:00:00+09:00", "body": "old question"},
        {"speaker": "ai", "ts": "2026-01-01T09:01:00+09:00", "body": "old answer", "provider": "Claude"},
    ])
    turn_store.touch_participant(doc_id=other["doc_id"], participant_key="user:reader", kind="user",
                                 display_name=None, read_upto=2)
    before = _conversation_state(other["doc_id"])
    assert before[0] != "migrated" and before[1] == 0 and before[2] == [("user:reader", 2)]
    url = f"/api/v1/conversation/{other['doc_id']}/turns"

    first = worker_client.get(url)
    again = worker_client.get(url, params={"include_head": 1})
    backward = worker_client.get(url, params={"before_seq": 3})

    for response in (first, again, backward):
        assert response.status_code == 200, response.json()
        assert [(t["seq"], t["speaker"], t["body"]) for t in response.json()["turns"]] == [
            (1, "user", "old question"), (2, "ai", "old answer")]
    assert _conversation_state(other["doc_id"]) == before


def test_card_token_still_may_not_read_a_document_of_another_flow(api_client, flow, project, admin_user):
    own = seed.documents.create_document(flow, admin_user, type_code="T")
    other_flow = seed.flows.create_flow(project)
    document = seed.documents.create_document(other_flow, admin_user, type_code="T")
    client = api_client(token=_card_token(flow, own, admin_user)["raw_token"])

    response = client.get(f"/api/v1/document/{document['doc_id']}/path")

    assert response.status_code == 403
    assert response.json()["error_message"] == "This token is not scoped to this document."
