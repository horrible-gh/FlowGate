"""POST /ai-invoke/start with ``client_device``: the screen a chat call was made from is fixed on the run and its
chat token; a value that is not a screen, or a screen on another scope, is refused before any run."""
import re

import pytest

from flowgate.account.identity.repository import tokens as stored_tokens
from flowgate.ai.invoke import service as ai_invoke_service
from testkit import seed, wait

CARD_WORD = re.compile("카드|カード|card", re.IGNORECASE)


@pytest.fixture
def tmp_path(tmp_path):
    """The test's folder below one named ``card``, as the folder of a command card's test run is."""
    folder = tmp_path / "card"
    folder.mkdir()
    return folder


def without_paths(prompt: str, folder) -> str:
    """The prompt's own words: it names the run's work folder, whose path below ``folder`` depends on the machine."""
    assert str(folder) in prompt
    return prompt.replace(str(folder), "")


@pytest.fixture
def conversation(flow, admin_user):
    return seed.conversations.create_conversation(flow, admin_user)


@pytest.mark.parametrize("device", ["mobile", "desktop", None])
def test_chat_start_fixes_its_screen_on_the_run_and_its_token(client, body, conversation, provider,
                                                              provider_process, tmp_path, device):
    provider_process.runs_until_cancelled()
    fields = {"client_device": device} if device else {}

    response = client.post("/api/v1/ai-invoke/start", json=body(action_scope="chat", doc_ref=conversation["doc_id"],
                                                                **fields))

    assert response.status_code == 200, response.json()
    wait.until(lambda: provider_process.calls, timeout=10, message="the chat run did not reach its provider")
    record = ai_invoke_service.get_run_record(response.json()["run_id"])
    assert record["client_device"] == device
    assert stored_tokens.get_by_id(record["token_id"])["client_device"] == device
    assert bool(CARD_WORD.search(without_paths(provider_process.prompts[0], tmp_path))) is (device != "mobile")


@pytest.mark.parametrize("fields", [
    pytest.param({"client_device": "watch"}, id="unknown-screen"),
    pytest.param({"client_device": ""}, id="empty-screen"),
    pytest.param({"client_device": "mobile", "action_scope": "edit"}, id="another-scope"),
])
def test_start_with_a_screen_that_is_not_one_or_off_a_chat_is_refused_before_any_run(client, body, conversation,
                                                                                    provider, provider_process,
                                                                                    fields):
    request = body(action_scope="chat", doc_ref=conversation["doc_id"])
    request.update(fields)

    response = client.post("/api/v1/ai-invoke/start", json=request)

    assert response.status_code == 422, response.json()
    assert "client_device" in [error["loc"] for error in response.json()["errors"]]
    assert provider_process.calls == []
