"""The chat call a stopped card run wakes: its wake section is read first, also through a template mention's
provider handoff, which renders the mention again from its record."""
import os

import pytest

from flowgate.ai.prompt import invoke_mention, terminal_prompt
from flowgate.ai.prompt.blocks import mention as mention_blocks
from flowgate.interaction.chat.runtime import card_followup
from testkit import seed, wait
from testkit.seed import ai_prompt

BASE = "https://example.invalid/flowgate/api/v1"
WAKE = "## 카드 실행이 멈춰서 다시 부른 호출"
POLICY = "배포 전에는 반드시 사용자에게 묻는다"


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


def test_wake_section_goes_in_front_of_a_legacy_mention():
    assert card_followup.with_wake_section("## Conversation\nbody", WAKE) == f"{WAKE}\n\n## Conversation\nbody"


def test_wake_section_says_why_the_chat_was_called_again():
    section = card_followup.wake_section("p.none.0001", "run-7", "error", 2, 3, "ko")

    assert section.startswith(WAKE + "\n---\n")
    assert "실행 run-7" in section and "멈춘 이유: 오류 (error)" in section and "후속 처리 2/3회째" in section
    assert card_followup.wake_section("p.none.0001", "run-1", "hold", 1, 3, "en").startswith("## Called again")


def test_template_mention_keeps_the_wake_section_on_the_cli_and_api_paths(flow, chat, admin_user):
    ai_prompt.write_policy(admin_user, "qa", POLICY)
    token = seed.tokens.issue_worker_token(chat, admin_user, action_scope="chat")
    mention = invoke_mention.build_conversation_mention(
        doc_id=chat["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=token["raw_token"], token_id=token["token_id"], api_base_url=BASE, user_id=admin_user["user_id"],
        source_access="read", command_execution=True, locale="ko")
    assert terminal_prompt.split(str(mention))[1].get("mention"), "the chat mention is not a template mention"
    section = card_followup.wake_section(flow["group_id"], "run-7", "error", 2, 3, "ko")

    woken = card_followup.with_wake_section(str(mention), section)
    cli = terminal_prompt.finalize(mention_blocks.provider_prompt(woken, "현재 작업 디렉터리"))
    messages = [{"role": "user", "content": mention_blocks.provider_prompt(woken, None)}]
    terminal_prompt.finalize_messages(messages)

    for prompt in (cli, messages[0]["content"]):
        assert prompt.startswith("## 지금 할 일\n")
        assert WAKE in prompt and "실행 run-7" in prompt and "후속 처리 2/3회째" in prompt
        assert prompt.index(WAKE) < prompt.index(POLICY)
    assert "현재 작업 디렉터리" in cli


def test_woken_chat_call_reaches_the_ai_with_the_wake_section(flow, chat, admin_user, ai_executor, storage_root):
    ai_prompt.write_policy(admin_user, "qa", POLICY)
    seed.providers.register_provider()
    row = {"group_id": flow["group_id"], "project_id": flow["project_id"], "user_id": admin_user["user_id"],
           "chat_doc_id": chat["doc_id"]}

    run_id = card_followup.start_chat(row, "run-7", "error", 2, 3)

    assert run_id
    wait.until(lambda: ai_executor.calls, timeout=30, message="the woken chat call never reached the AI")
    prompt = ai_executor.prompts[-1]
    assert prompt.startswith("## 지금 할 일\n")
    assert WAKE in prompt and "실행 run-7" in prompt and "후속 처리 2/3회째" in prompt
    assert prompt.index(WAKE) < prompt.index(POLICY)
