"""A chat call that asks for more than reading (edit, edit-once, execute) while a card holds its Flow is taken as a
read call: no 409, a read token with no command access, the user's mode and edit-once grant untouched. Only the
wake-up call of a card run's chat is still refused (and retried)."""
import os

import pytest
from fastapi import HTTPException

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases
from flowgate.ai.prompt import invoke_mention
from flowgate.ai.prompt.blocks.blocks import chat_mode
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run import editing
from flowgate.flow.graph.store import run_store
from flowgate.interaction.chat.repository import user_chat_source_access
from flowgate.interaction.chat.runtime import card_followup
from testkit import seed, wait
from testkit.seed import flow_card

BASE = "https://example.invalid/flowgate/api/v1"
WIDER = ["edit", "edit_once", "execute"]
CARD_POLICY = {
    "ko": "카드가 실행 중이라 이번 호출은 읽기로 처리됩니다.",
    "ja": "カード実行中のため、今回の呼び出しは読み取りとして処理されます。",
    "en": "A card is running, so this invocation is handled as read.",
}
CHOSEN = {"ko": "사용자가 고른 모드입니다.", "ja": "ユーザーが選んだモードです。", "en": "The user chose this mode."}


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture
def card_run(monkeypatch):
    """``card_run(status)``: the Flow's Graph run is in ``status`` (None: no run), judged by the real ``run.editing``
    hooks; a run read observes a card at work while one is set."""
    state = {"run": None}
    original = graph_execution_hooks.call

    def call(action, *args, **kwargs):
        if action == "chat_run_locked":
            return editing.chat_run_locked(*args, **kwargs)
        if action == "chat_source_refusal":
            return editing.chat_source_refusal(*args, **kwargs)
        if action == "chat_read_observation":
            return state["run"] is not None
        return original(action, *args, **kwargs)

    monkeypatch.setattr(graph_execution_hooks, "call", call)
    monkeypatch.setattr(run_store, "active_run", lambda group_id: state["run"])

    def set_status(status):
        state["run"] = {"run_id": "run-card", "status": status} if status else None

    return set_status


def issue(flow, chat, user, **kwargs):
    return token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                               doc_ref=chat["doc_id"], issued_to=user["user_id"], **kwargs)


def saved(flow, user):
    row = user_chat_source_access.get(user["user_id"], flow["project_id"], flow["group_id"]) or {}
    return row.get("source_access_mode"), row.get("one_shot_token_id")


@pytest.mark.parametrize("status", ["running", "paused", "stopping"])
@pytest.mark.parametrize("mode", WIDER)
def test_a_wider_mode_chat_is_issued_a_read_token_while_the_run_holds_the_flow(
        flow, chat, admin_user, card_run, mode, status):
    flow_card.chat_mode(admin_user, flow, mode)
    card_run(status)

    issued = issue(flow, chat, admin_user)

    assert (issued["source_access"], issued["command_access"]) == ("read", None)
    assert issued["one_shot_claimed"] is False and issued["card_read"] is True
    stored = token_service.inspect_for_replay(issued["raw_token"])
    assert (stored["source_access"], stored.get("command_access")) == ("read", None)
    assert saved(flow, admin_user) == (mode, None)


@pytest.mark.parametrize("status", [None, "idle"])
@pytest.mark.parametrize("mode,grant", [("edit", ("read_write", None)), ("execute", ("read", "execute")),
                                        ("edit_once", ("read_write", None)), ("read_only", ("read", None))])
def test_without_a_card_every_mode_keeps_its_grant(flow, chat, admin_user, card_run, status, mode, grant):
    flow_card.chat_mode(admin_user, flow, mode)
    card_run(status)

    issued = issue(flow, chat, admin_user)

    assert (issued["source_access"], issued["command_access"]) == grant
    assert issued["card_read"] is False
    assert issued["one_shot_claimed"] is (mode == "edit_once")


def test_a_read_chat_while_the_run_holds_the_flow_is_an_ordinary_read_chat(flow, chat, admin_user, card_run):
    card_run("running")

    issued = issue(flow, chat, admin_user)

    assert (issued["source_access"], issued["card_read"]) == ("read", False)


@pytest.mark.parametrize("holder,downgraded", [("new", True), ("edit", True), ("chat", False)])
def test_the_group_lease_downgrades_only_when_a_card_holds_it(
        flow, chat, admin_user, card_run, monkeypatch, holder, downgraded):
    flow_card.chat_mode(admin_user, flow, "edit")
    monkeypatch.setattr(group_ai_leases, "get_active",
                        lambda group_id: {"group_id": group_id, "run_id": "r-1", "action_scope": holder})

    issued = issue(flow, chat, admin_user)

    assert issued["card_read"] is downgraded
    assert issued["source_access"] == ("read" if downgraded else "read_write")


@pytest.mark.parametrize("mode", WIDER)
def test_the_wake_up_policy_is_still_refused_and_claims_nothing(flow, chat, admin_user, card_run, mode):
    flow_card.chat_mode(admin_user, flow, mode)
    card_run("running")

    with pytest.raises(HTTPException) as refused:
        issue(flow, chat, admin_user, chat_while_card_runs=token_service.CARD_RUN_REFUSE)

    assert refused.value.status_code == 409 and refused.value.detail["code"] == "graph_run_locked"
    assert saved(flow, admin_user) == (mode, None)


def test_a_call_admitted_as_read_stays_read_after_the_card_ended(flow, chat, admin_user, card_run):
    flow_card.chat_mode(admin_user, flow, "edit_once")
    card_run(None)

    issued = issue(flow, chat, admin_user, chat_while_card_runs=token_service.CARD_RUN_READ)

    assert (issued["source_access"], issued["command_access"], issued["one_shot_claimed"]) == ("read", None, False)
    assert saved(flow, admin_user) == ("edit_once", None)


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
@pytest.mark.parametrize("source,command", [("read", None), ("read_write", None), ("read", "execute")])
def test_the_mode_block_of_a_card_read_call_keeps_the_read_rules_without_the_chosen_mode_sentence(
        locale, source, command):
    text = chat_mode.current_mode_section(source_access=source, command_access=command, locale=locale,
                                          card_read=True)
    plain = chat_mode.current_mode_section(source_access="read", locale=locale)

    assert CARD_POLICY[locale] in text and CHOSEN[locale] not in text
    assert text.splitlines()[:4] == plain.splitlines()[:4]
    assert "chat_command_execute_mode_denied" not in text


@pytest.mark.parametrize("mode,card", [("edit", True), ("execute", True), ("read_only", False)])
def test_the_chat_mention_says_the_call_reads_only_because_of_the_card(flow, chat, admin_user, mode, card):
    flow_card.chat_mode(admin_user, flow, mode)

    text = str(invoke_mention.build_conversation_mention(
        doc_id=chat["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token="not-a-real-token", token_id="tok-card", api_base_url=BASE, user_id=admin_user["user_id"],
        source_access="read", locale="ko"))

    assert (CARD_POLICY["ko"] in text) is card


def start_chat_call(flow, chat, user, provider, **kwargs):
    """An in-app chat AI call of ``user`` on ``chat`` (the admission path); returns the run id and its token."""
    from flowgate.ai.invoke import service as ai_invoke_service

    seen = {}

    def mention_builder(raw_token, _scratch_dir):
        rec = token_service.inspect_for_replay(raw_token)
        seen.update(rec)
        return invoke_mention.build_conversation_mention(
            doc_id=chat["doc_id"], project=flow["project_id"], module=None, group_name=flow["group_id"],
            raw_token=raw_token, token_id=rec["token_id"], api_base_url=BASE, user_id=user["user_id"],
            source_access=rec.get("source_access"), command_access=rec.get("command_access"),
            command_execution=True, locale="ko")

    result = ai_invoke_service.start_run(
        project_id=flow["project_id"], module=None, group_id=flow["group_id"], doc_ref=chat["doc_id"],
        action_scope="chat", mode="single", continuation_target_seq=None, continuation_review_mode=False,
        continuation_instruction_mode=None, continuation_locale=None, issued_to=user["user_id"], api_base_url=BASE,
        mention_builder=mention_builder, provider_id=str(provider["id"]), provider_pinned=True, **kwargs)
    return str(result["run_id"]), seen


@pytest.mark.parametrize("mode", WIDER)
def test_a_wider_mode_chat_call_starts_as_a_read_chat_while_a_card_runs(
        flow, chat, admin_user, card_run, ai_executor, storage_root, mode):
    provider = seed.providers.register_provider()
    flow_card.chat_mode(admin_user, flow, mode)
    card_run("running")

    run_id, token = start_chat_call(flow, chat, admin_user, provider)

    assert (token["source_access"], token.get("command_access")) == ("read", None)
    assert chat_ai_leases.observation(run_id, chat["doc_id"]) is True
    assert saved(flow, admin_user) == (mode, None)
    wait.until(lambda: ai_executor.calls, timeout=30, message="the read chat call never reached the AI")
    assert CARD_POLICY["ko"] in ai_executor.prompts[-1]


def test_the_wake_up_call_is_refused_while_a_card_runs(flow, chat, admin_user, card_run, storage_root):
    seed.providers.register_provider()
    flow_card.chat_mode(admin_user, flow, "edit")
    card_run("running")
    row = {"group_id": flow["group_id"], "project_id": flow["project_id"], "user_id": admin_user["user_id"],
           "chat_doc_id": chat["doc_id"]}

    with pytest.raises(HTTPException) as refused:
        card_followup.start_chat(row, "run-card", "error", 1, 3)

    assert refused.value.status_code == 409 and refused.value.detail["code"] == "graph_run_locked"
