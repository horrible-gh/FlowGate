"""POST /api/v1/conversation/{doc_id}/turn: an AI worker registers its reply with its chat token (accepted replies, dry runs)."""
from testkit import seed
from testkit.seed import workspace_conversation as chats


# Text a lossy transport leaves behind: it carries the Unicode replacement character.
BROKEN = "broken " + chr(0xFFFD) + " text"


def payload(token, body="done", **extra):
    return {"body": body, "idempotency_key": token["token_id"], **extra}


# ── accepted replies ────────────────────────────────────────────────────────

def test_worker_registers_one_ai_turn(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True and body["replayed"] is False and body["head_seq"] == 1
    assert body["message"] == "Turn 1 appended. You may end the session."
    assert body["turn"]["seq"] == 1 and body["turn"]["speaker"] == "ai" and body["turn"]["body"] == "done"
    assert body["turn"]["participant_key"] == f"provider:unbound:{chat_token['token_id']}"
    assert body["me"]["kind"] == "ai" and body["me"]["last_written_seq"] == 1


def test_display_name_hint_names_an_unbound_worker(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, display_name="Codex"))

    assert response.status_code == 201
    assert response.json()["turn"]["display_name"] == "Codex"


def test_worker_bound_to_a_provider_speaks_under_the_providers_name(api_client, conversation, admin_user):
    provider = seed.providers.register_provider(name="Claude Test")
    token = chats.chat_token(conversation, admin_user, provider_id=provider["id"])

    response = api_client(token=token["raw_token"]).post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                                         json=payload(token, display_name="ignored"))

    assert response.status_code == 201
    assert response.json()["turn"]["participant_key"] == f"provider:{provider['id']}"
    assert response.json()["turn"]["display_name"] == "Claude Test"


def test_turn_follows_the_humans_turns_in_the_conversation(worker_client, client, conversation, chat_token, admin_user):
    chats.add_user_turn(conversation, admin_user, "question")

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, based_on_seq=1))

    assert response.status_code == 201
    assert response.json()["turn"]["seq"] == 2 and response.json()["turn"]["based_on_seq"] == 1
    turns = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]
    assert [t["speaker"] for t in turns] == ["user", "ai"]


def test_token_is_used_up_and_a_repeat_replays_the_recorded_turn(worker_client, conversation, chat_token):
    first = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    again = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["turn"]["seq"] == 1
    assert again.json()["message"] == "Turn 1 already recorded. You may end the session."


def test_repeat_with_another_body_is_a_conflict(worker_client, conversation, chat_token):
    worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body="something else"))

    assert response.status_code == 409
    assert response.json()["ok"] is False and "different body" in response.json()["error_message"]


def test_used_token_without_a_recorded_turn_is_refused(worker_client, conversation, chat_token):
    chats.consume_chat_token(conversation, chat_token)

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    assert response.status_code == 401
    assert response.json()["error_message"] == "Token has already been used"


# ── dry run ─────────────────────────────────────────────────────────────────

def test_dry_run_registers_nothing_and_leaves_the_token_usable(worker_client, client, conversation, chat_token):
    dry = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                             json=payload(chat_token, dry_run=True))

    assert dry.status_code == 200
    assert dry.json()["dry_run"] is True and dry.json()["corrupted"] is False
    assert dry.json()["encoding_probe"] == "absent" and dry.json()["dry_run_count"] == 1
    assert client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"] == []
    real = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))
    assert real.status_code == 201


def test_dry_runs_stop_at_the_per_token_limit(worker_client, conversation, chat_token):
    statuses = []
    for _ in range(30):
        response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                      json=payload(chat_token, dry_run=True))
        statuses.append(response.status_code)
        if response.status_code == 429:
            break

    assert statuses[-1] == 429 and set(statuses[:-1]) == {200}
    assert "Dry-run limit" in response.json()["error_message"]


def test_dry_run_reports_a_corrupted_body_without_refusing_it(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body=BROKEN, dry_run=True))

    assert response.status_code == 200
    assert response.json()["corrupted"] is True and response.json()["message"]
