"""What the screen shows is what a chat call gets: a chat whose stored mode is read only can never change the source,
whether the user calls it or a stopped card run wakes it. Starting cards never changes the stored mode, an edit-once goes
on with the work of the cards it started, and every change of the mode is told to the open screens of its user."""
import os
from types import SimpleNamespace

import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.interaction.chat.repository import user_chat_source_access
from flowgate.interaction.chat.runtime import card_followup
from testkit import seed, wait
from testkit.fakes.flow_graph import ai_starts  # noqa: F401 -- fixture of card_run
from testkit.seed import flow_card, flow_card_review

EVENT = "chat_source_mode_changed"
REPORT_ONLY = "이번 호출에는 편집 권한이 없습니다."
GO_ON = "채팅에서 직접 수정"


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture
def card_run(flow, admin_user, storage_root, ai_starts):  # noqa: F811
    """``card_run()`` starts the Flow's Graph run (a person's card is open in it), working, and returns it."""
    def start():
        run = flow_card_review.person_card_run(flow, admin_user)
        set_status(run, "running")
        return run

    return start


def set_status(run, status):
    get_store()._execute("UPDATE graph_runs SET status = ? WHERE run_id = ?", [status, run["run_id"]])


def issue(flow, chat, user, shown=None):
    return token_service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                               doc_ref=chat["doc_id"], issued_to=user["user_id"], client_source_access_mode=shown)


def mode_of(flow, user):
    return user_chat_source_access.resolve_source_access_mode(user["user_id"], flow["project_id"], flow["group_id"])


def grant(token):
    """(what the source tools let this stored token do, its command access)."""
    return tool_registry.kind_for_token(token)[0], token.get("command_access")


def token_of_run(run_id):
    row = get_store()._fetch_one("SELECT token_id FROM tokens WHERE ai_run_id = ?", [run_id])
    return db_tokens.get_by_id(row["token_id"])


def chat_row(flow, chat, user):
    return {"group_id": flow["group_id"], "project_id": flow["project_id"], "user_id": user["user_id"],
            "chat_doc_id": chat["doc_id"]}


def arm_with(flow, chat, user, issued):
    """The chat call ``issued`` has just started the Flow's cards."""
    return card_followup.arm(SimpleNamespace(
        scope=SimpleNamespace(user_id=user["user_id"], project_id=flow["project_id"], ai_run_id="run-own"),
        token=db_tokens.get_by_id(issued["token_id"]), chat_doc_id=chat["doc_id"], group={"group_id": flow["group_id"]}))


@pytest.mark.parametrize("shown,expected", [("read_only", ("read", None)), ("execute", ("read", "execute")),
                                            ("edit", ("read_write", None))])
def test_a_called_and_a_woken_chat_get_exactly_the_mode_shown(
        flow, chat, admin_user, ai_executor, storage_root, shown, expected):
    seed.providers.register_provider()
    flow_card.chat_mode(admin_user, flow, shown)

    called = db_tokens.get_by_id(issue(flow, chat, admin_user, shown)["token_id"])
    woken = token_of_run(card_followup.start_chat(chat_row(flow, chat, admin_user), "run-7", "error", 1, 3))

    assert grant(called) == expected
    assert grant(woken) == expected
    assert mode_of(flow, admin_user) == shown
    wait.until(lambda: ai_executor.calls, timeout=30, message="the woken chat call never reached the AI")
    prompt = ai_executor.prompts[-1]
    assert (GO_ON in prompt, REPORT_ONLY in prompt) == ((True, False) if shown == "edit" else (False, True))


def test_an_edit_once_picked_while_cards_run_is_kept_for_the_users_next_message(
        flow, chat, admin_user, ai_executor, storage_root):
    seed.providers.register_provider()
    flow_card.chat_mode(admin_user, flow, "edit_once")

    woken = token_of_run(card_followup.start_chat(chat_row(flow, chat, admin_user), "run-7", "error", 1, 3))

    assert grant(woken) == ("read", None)
    assert mode_of(flow, admin_user) == "edit_once"
    wait.until(lambda: ai_executor.calls, timeout=30, message="the woken chat call never reached the AI")
    assert REPORT_ONLY in ai_executor.prompts[-1] and "카드가 실행 중이라" not in ai_executor.prompts[-1]


def test_an_edit_once_that_starts_cards_goes_on_in_the_call_their_stop_wakes(
        flow, chat, admin_user, card_run, ai_executor):
    seed.providers.register_provider()
    flow_card.chat_mode(admin_user, flow, "edit_once")

    own = issue(flow, chat, admin_user)
    user_chat_source_access.commit(admin_user["user_id"], flow["project_id"], flow["group_id"], own["token_id"], now_iso())
    run = card_run()

    assert arm_with(flow, chat, admin_user, own) is True
    # The call was a copied mention: it reads while the cards hold the Flow, as the screen shows, and its edit-once
    # goes on in the call their stop wakes.
    assert grant(db_tokens.get_by_id(own["token_id"])) == ("read", None)
    assert mode_of(flow, admin_user) == "read_only"

    set_status(run, "idle")
    card_followup.on_run_stopped(flow["group_id"], run["run_id"], "needs_intervention")
    wait.until(lambda: (card_followup.get(flow["group_id"]) or {}).get("last_wake_ai_run_id"), timeout=30,
               message="the stopped card run never woke its chat")

    woken = token_of_run(card_followup.get(flow["group_id"])["last_wake_ai_run_id"])
    assert grant(woken) == ("read_write", None)
    assert mode_of(flow, admin_user) == "read_only"


def test_read_pressed_after_the_start_stays_read(flow, chat, admin_user, card_run):
    flow_card.chat_mode(admin_user, flow, "edit")
    issued = issue(flow, chat, admin_user)
    flow_card.chat_mode(admin_user, flow, "read_only")
    card_run()

    assert arm_with(flow, chat, admin_user, issued) is True

    assert mode_of(flow, admin_user) == "read_only"


def test_every_change_of_the_mode_is_told_to_the_users_own_screens(flow, chat, admin_user, outsider, event_sink):
    event_sink.subscribe(admin_user["user_id"])
    event_sink.subscribe(outsider["user_id"])

    def told():
        return [event for event in event_sink.drain() if event.event_type == EVENT]

    flow_card.chat_mode(admin_user, flow, "edit_once")
    assert len(told()) == 1
    issued = issue(flow, chat, admin_user)
    assert issued["one_shot_claimed"] and len(told()) == 2
    token_service.revoke(issued["token_id"], reason="test")
    assert mode_of(flow, admin_user) == "edit_once" and len(told()) == 3

    assert {(e.audience, e.project, e.group_id) for e in told()} == {
        (admin_user["user_id"], flow["project_id"], flow["group_id"])}
