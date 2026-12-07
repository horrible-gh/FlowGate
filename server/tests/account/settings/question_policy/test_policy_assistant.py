"""The policy assistant: a bounded, owner-only conversation that drafts a policy and never saves it.

The AI call is a stand-in (``policy_ai``); the assistant's real worker thread, retries and reply parsing run.
``provider_required`` cannot be reached over HTTP: an empty ``provider_id`` is refused by the request model first.
"""
import json

import pytest

from testkit import seed, wait

MESSAGE = {"role": "user", "content": "Change the UI questions"}


@pytest.fixture
def provider(store):
    return seed.providers.register_provider()


def start_body(provider, **extra):
    return {"provider_id": provider["id"], "body": "", "messages": [], **extra}


def settle(client, request_id):
    """Wait until the request is no longer running and return its result."""
    path = f"/api/v1/me/question-policy/assistant/{request_id}"

    def finished():
        body = client.get(path).json()
        return body if body["status"] != "running" else None

    return wait.until(finished, timeout=10)


def test_a_conversation_starts_running_and_its_reply_is_read_back(user_client, provider, policy_ai):
    response = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider))

    body = response.json()
    assert response.status_code == 200 and set(body) == {"request_id", "status"}
    assert body["status"] == "running" and body["request_id"].startswith("policy_")
    result = settle(user_client, body["request_id"])
    assert result == {"status": "completed", "reply": policy_ai.good_reply}
    again = user_client.get(f"/api/v1/me/question-policy/assistant/{body['request_id']}")
    assert again.status_code == 200 and again.json() == result


def test_the_prompt_carries_the_existing_policy_and_the_conversation(user_client, user, provider, policy_ai):
    response = user_client.post("/api/v1/me/question-policy/assistant",
                                json=start_body(provider, body="Existing policy text.", messages=[MESSAGE]))

    assert response.status_code == 200
    settle(user_client, response.json()["request_id"])
    call = policy_ai.calls[0]
    assert call["provider"]["id"] == provider["id"] and call["user_id"] == user["user_id"]
    assert "Existing policy text." in call["text"] and "Change the UI questions" in call["text"]


@pytest.mark.parametrize("section, locale, topic, language", [
    ("qa", "ja", "decide autonomously", "Reply in Japanese."),
    ("report", "en", "work report", "Reply in English."),
    ("test", "ko", "handle tests", "Reply in Korean."),
])
def test_the_section_and_the_language_shape_the_prompt(user_client, provider, policy_ai, section, locale, topic, language):
    response = user_client.post("/api/v1/me/question-policy/assistant",
                                json=start_body(provider, section=section, locale=locale))

    assert response.status_code == 200
    settle(user_client, response.json()["request_id"])
    assert topic in policy_ai.prompts[0] and language in policy_ai.prompts[0]


def test_a_request_is_running_until_the_ai_answers(user_client, provider, policy_ai):
    policy_ai.hold()
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    waiting = user_client.get(f"/api/v1/me/question-policy/assistant/{request_id}")

    assert waiting.status_code == 200 and waiting.json() == {"status": "running"}
    policy_ai.release()
    assert settle(user_client, request_id)["status"] == "completed"


def test_a_second_conversation_of_the_same_user_is_busy_while_one_runs(user_client, api_client, provider, policy_ai):
    policy_ai.hold()
    first = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider))
    assert first.status_code == 200

    busy = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider))

    assert busy.status_code == 409 and busy.json()["detail"] == {"code": "policy_assistant_busy"}
    neighbour = api_client(seed.users.create_user())
    assert neighbour.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).status_code == 200
    policy_ai.release()
    settle(user_client, first.json()["request_id"])
    assert user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).status_code == 200


@pytest.mark.parametrize("reply, code", [
    ("this is not json", "reply_invalid"),
    (json.dumps({"message": "ok", "policy": "x" * 4001}), "policy_too_long"),
])
def test_an_unreadable_or_too_long_reply_fails_after_three_attempts(user_client, provider, policy_ai, reply, code):
    from flowgate.workspace.question import policy_assistant

    policy_ai.always(reply)
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    assert result == {"status": "failed", "error_code": code}
    assert len(policy_ai.calls) == 3
    assert policy_assistant.RETRY_NOTES[code] in policy_ai.prompts[1] and policy_assistant.RETRY_NOTES[code] in policy_ai.prompts[2]


def test_an_unreadable_reply_is_asked_again_with_a_format_note_and_then_succeeds(user_client, provider, policy_ai):
    from flowgate.workspace.question import policy_assistant

    policy_ai.reply("not json")
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    assert result == {"status": "completed", "reply": policy_ai.good_reply}
    assert len(policy_ai.calls) == 2
    assert policy_ai.prompts[0] != policy_ai.prompts[1] and policy_assistant.RETRY_NOTES["reply_invalid"] in policy_ai.prompts[1]


@pytest.mark.parametrize("codes, outcome, calls", [
    (["execution_failed", "remote_execution_failed"], "completed", 3),
    (["timeout", "transport_failed"], "completed", 3),
    (["timeout", "timeout"], "timeout", 2),
    (["execution_failed"] * 3, "execution_failed", 3),
    (["provider_unavailable"], "provider_unavailable", 1),
    (["remote_agent_offline"], "remote_agent_offline", 1),
    (["provider_launch_failed"], "provider_launch_failed", 1),
])
def test_transient_failures_are_retried_and_a_switched_off_ai_is_not(user_client, provider, policy_ai, codes, outcome, calls):
    policy_ai.reply(*[ValueError(code) for code in codes])
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    expected = {"status": "completed", "reply": policy_ai.good_reply} if outcome == "completed" else {
        "status": "failed", "error_code": outcome}
    assert result == expected and len(policy_ai.calls) == calls


def test_a_retry_after_a_timeout_asks_for_the_draft_now_and_keeps_that_note(user_client, provider, policy_ai):
    from flowgate.workspace.question import policy_assistant

    policy_ai.reply(ValueError("timeout"), "not json", json.dumps({"message": "ok", "choices": [], "policy": "- draft"}))
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    assert result["status"] == "completed" and result["reply"]["policy"] == "- draft" and len(policy_ai.calls) == 3
    draft_now, reformat = policy_assistant.RETRY_NOTES["timeout"], policy_assistant.RETRY_NOTES["reply_invalid"]
    assert draft_now not in policy_ai.prompts[0]
    assert draft_now in policy_ai.prompts[1] and draft_now in policy_ai.prompts[2] and reformat in policy_ai.prompts[2]


def test_a_remote_ai_gets_far_longer_than_one_reply_to_write_the_draft():
    from flowgate.workspace.question import policy_assistant

    assert policy_assistant.REMOTE_TIMEOUT >= 3 * policy_assistant.TIMEOUT
    assert policy_assistant.REMOTE_AGENT_MARGIN > 0


def test_an_unexpected_failure_answers_a_code_only(user_client, provider, policy_ai):
    policy_ai.reply(RuntimeError("secret internal text with sk-123"))
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    assert result == {"status": "failed", "error_code": "policy_assistant_failed"} and len(policy_ai.calls) == 1


def test_an_imperfect_reply_is_read_leniently(user_client, provider, policy_ai):
    text = ('Here is the next question.\n```json\n{"message": "How far should the AI go?", "note": "x", '
            '"choices": ["A", {"label": "B", "recommended": true}, "C", "D", "E"], "policy": null}\n```')
    policy_ai.reply(text)
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    reply = settle(user_client, request_id)["reply"]

    assert reply["message"] == "How far should the AI go?" and reply["policy"] is None
    assert [(c["label"], c["recommended"]) for c in reply["choices"]] == [
        ("A", False), ("B", True), ("C", False), ("D", False)]


def test_a_drafted_policy_is_returned_but_never_saved(user_client, provider, policy_ai):
    policy_ai.reply(json.dumps({"message": "Understood.", "choices": [], "policy": "Ask only about UI."}))
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]

    result = settle(user_client, request_id)

    assert result["reply"]["policy"] == "Ask only about UI."
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == ""


def test_an_ai_that_is_not_selectable_is_refused_and_nothing_starts(user_client, policy_ai):
    response = user_client.post("/api/v1/me/question-policy/assistant", json={"provider_id": "no-such-ai"})

    assert response.status_code == 409 and response.json()["detail"] == {"code": "provider_unavailable"}
    assert policy_ai.calls == []


def test_a_conversation_beyond_the_size_limit_is_refused_and_nothing_starts(user_client, provider, policy_ai):
    messages = [{"role": "user", "content": "x" * 10000} for _ in range(5)]

    response = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider, messages=messages))

    assert response.status_code == 422 and response.json()["detail"] == {"code": "policy_conversation_too_long"}
    assert policy_ai.calls == []
    assert user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).status_code == 200


@pytest.mark.parametrize("change", [
    {"provider_id": ""},
    {"body": "x" * 4001},
    {"messages": [MESSAGE] * 101},
    {"messages": [{"role": "user", "content": ""}]},
    {"messages": [{"role": "system", "content": "x"}]},
    {"locale": "fr"},
    {"section": "summary"},
])
def test_an_invalid_start_is_refused_by_the_request_model(user_client, provider, policy_ai, change):
    response = user_client.post("/api/v1/me/question-policy/assistant", json={**start_body(provider), **change})

    assert response.status_code == 422
    assert policy_ai.calls == []


def test_a_request_that_does_not_exist_is_not_found(user_client):
    response = user_client.get("/api/v1/me/question-policy/assistant/policy_unknown")

    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "policy_assistant_request_not_found"}


def test_a_request_of_another_user_is_not_found_for_everyone_else(user_client, api_client, provider, policy_ai):
    request_id = user_client.post("/api/v1/me/question-policy/assistant", json=start_body(provider)).json()["request_id"]
    settle(user_client, request_id)

    other = api_client(seed.users.create_user()).get(f"/api/v1/me/question-policy/assistant/{request_id}")

    assert other.status_code == 404 and other.json()["detail"] == {"code": "policy_assistant_request_not_found"}
    assert user_client.get(f"/api/v1/me/question-policy/assistant/{request_id}").status_code == 200


def test_the_assistant_lists_the_ai_the_user_may_pick(user_client, provider):
    response = user_client.get("/api/v1/me/question-policy/assistant/providers")

    assert response.status_code == 200
    assert {"id": provider["id"], "name": provider["name"]} in response.json()["providers"]


def test_the_policy_assistant_routes_require_signing_in(anon_client, api_client):
    garbage = api_client(token="not-a-token")

    assert anon_client.get("/api/v1/me/question-policy/assistant/providers").status_code == 401
    assert anon_client.post("/api/v1/me/question-policy/assistant", json={"provider_id": "x"}).status_code == 401
    assert anon_client.get("/api/v1/me/question-policy/assistant/req-1").status_code == 401
    assert garbage.post("/api/v1/me/question-policy/assistant", json={"provider_id": "x"}).status_code == 401
