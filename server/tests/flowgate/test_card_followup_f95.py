"""F95: the chat that started a card run wakes up when the run stops (카드 후속 처리)."""
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from flowgate.interaction.chat.repository import user_chat_command_policy as policy_db
from flowgate.interaction.chat.repository import user_chat_execution_limits as limits_db
from flowgate.interaction.chat.repository import user_chat_settings as chat_settings_db
from flowgate.interaction.chat.repository import user_chat_source_access as access
from flowgate.interaction.chat.runtime import card_followup as followup
from flowgate.interaction.chat.runtime import settings
from flowgate.flow.graph.ports import run_stop_hooks

USER, PROJECT, FLOW, CHAT = "u1", "fgp", "fgp.v02.0001", "fgp.v02.0001.0002-CH"
T0 = "2026-12-01T00:00:00Z"


class Store:
    def __init__(self, connection):
        self.db = connection
        self.db.row_factory = sqlite3.Row

    def _execute(self, sql, params=()):
        cursor = self.db.execute(sql, params)
        self.db.commit()
        return cursor

    def _execute_affected(self, sql, params=()):
        cursor = self.db.execute(sql, params)
        self.db.commit()
        return cursor.rowcount

    def _fetch_one(self, sql, params=()):
        row = self.db.execute(sql, params).fetchone()
        return dict(row) if row else None

    @contextmanager
    def transaction(self):
        yield self

    def table_exists(self, name):
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone() is not None


@pytest.fixture
def store(migrated_sqlite_db, monkeypatch):
    db = sqlite3.connect(str(migrated_sqlite_db("card_followup_f95.db")), check_same_thread=False)
    value = Store(db)
    for module in (limits_db, chat_settings_db, policy_db, access, followup, settings):
        monkeypatch.setattr(module, "get_store", lambda: value)
    # the Flow's run as ``arm`` reads it: ``running`` is the answer to every read, or a list of answers in turn.
    value.running = True

    def running(_flow_id):
        if isinstance(value.running, list):
            return value.running.pop(0) if len(value.running) > 1 else value.running[0]
        return value.running

    monkeypatch.setattr(followup, "_running", running)
    yield value
    db.close()


@pytest.fixture
def woken(store, monkeypatch):
    """Wake-ups run inline; ``calls`` records each chat start, the run reads idle."""
    calls = []

    class InlineThread:
        def __init__(self, target, args, **_kw):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(followup.threading, "Thread", InlineThread)
    monkeypatch.setattr(followup, "SETTLE_GRACE_SEC", 0)
    monkeypatch.setattr(followup, "START_RETRY_SEC", 0)
    state = {"idle": True}
    monkeypatch.setattr(followup, "_run_idle", lambda run_id: state["idle"])

    def start_chat(row, run_id, reason, number, limit, locale="ko"):
        calls.append({"run_id": run_id, "reason": reason, "number": number, "limit": limit, "chat": row["chat_doc_id"]})
        return f"ai-wake-{len(calls)}"

    monkeypatch.setattr(followup, "start_chat", start_chat)
    return SimpleNamespace(calls=calls, state=state, store=store)


def caller(ai_run_id="ai-user-1", source_access="read_write", chat=CHAT):
    return SimpleNamespace(scope=SimpleNamespace(user_id=USER, project_id=PROJECT, ai_run_id=ai_run_id),
                           token={"source_access": source_access, "ai_run_id": ai_run_id, "doc_ref": chat},
                           chat_doc_id=chat, group={"group_id": FLOW})


def mode():
    return access.resolve_source_access_mode(USER, PROJECT, FLOW)


# ── 카드 후속 처리 setting ─────────────────────────────────────────────────────

def save_limit(value):
    """The setting is one value per user (the ⚙ window saves it through /me/chat-settings)."""
    settings.save_chat_settings(USER, {"card_followup_limit": value})


@pytest.mark.parametrize("value", [None, 0, 1, 3, 10])
def test_setting_round_trip(store, value):
    assert settings.save_chat_settings(USER, {"card_followup_limit": value})["settings"]["card_followup_limit"] == value
    assert settings.card_followup_limit_safe(USER) == (3 if value is None else value)


@pytest.mark.parametrize("value", [-1, 11, True, 1.5, "3"])
def test_setting_refuses_bad_values(store, value):
    with pytest.raises(settings.ChatSettingsError) as caught:
        settings.save_chat_settings(USER, {"card_followup_limit": value})
    assert caught.value.field == "card_followup_limit"


def test_setting_default_is_three(store):
    assert settings.execution_limits_safe(USER)["card_followup_limit"] is None
    assert settings.card_followup_limit_safe(USER) == 3
    assert settings.card_followup_limit_safe(None) == 3


# ── arm ────────────────────────────────────────────────────────────────────

def test_edit_chat_arms(store):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller())
    row = followup.get(FLOW)
    assert (row["chat_doc_id"], row["armed_mode"], row["state"], row["wakes_used"]) == (CHAT, "edit", "armed", 0)
    assert mode() == "edit"


def test_edit_once_chat_keeps_edit_once_until_the_work_is_over(store):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)          # the call's claim already turned it to read only
    followup.arm(caller())
    assert followup.get(FLOW)["armed_mode"] == "edit_once"
    assert mode() == "edit_once"


def test_read_chat_never_arms(store):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    followup.arm(caller(source_access="read"))
    assert followup.get(FLOW) is None


def test_start_that_runs_nothing_arms_nothing(store):
    """seq 26: "전체 실행" with no card to run left the run idle; nothing may wait for a stop that never comes."""
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)          # the edit-once call's claim
    store.running = False
    assert followup.arm(caller()) is False
    assert followup.get(FLOW) is None
    assert mode() == "read_only"


def test_stale_armed_row_of_this_chat_is_closed_when_nothing_runs(store):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    assert followup.arm(caller()) is True
    assert mode() == "edit_once"
    store.running = False                                         # e.g. a row left armed before this fix
    assert followup.arm(caller(ai_run_id="ai-user-2")) is False
    assert followup.get(FLOW)["state"] == "done"
    assert mode() == "read_only"


def test_another_chats_armed_row_is_left_alone(store):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller(chat="fgp.v02.0001.0009-CH"))
    store.running = False
    assert followup.arm(caller()) is False
    row = followup.get(FLOW)
    assert (row["chat_doc_id"], row["state"]) == ("fgp.v02.0001.0009-CH", "armed")


def test_run_stopping_while_arming_leaves_nothing_armed(store):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    store.running = [True, False]                                 # running at the check, idle after the row
    assert followup.arm(caller()) is False
    assert followup.get(FLOW)["state"] == "done"
    assert mode() == "read_only"


@pytest.mark.parametrize("limit,wakes", [(None, True), (0, False), (1, True)])
def test_start_answer_says_whether_the_chat_is_called_again(store, limit, wakes):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    save_limit(limit)
    result = followup.after_start(caller(), {"flow_id": FLOW})
    assert result["followup"] == {"wakes": wakes}
    store.running = False
    assert followup.after_start(caller(), {"flow_id": FLOW})["followup"] == {"wakes": False}


# ── wake ───────────────────────────────────────────────────────────────────

def test_stop_wakes_the_chat_once(woken):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller())
    followup.on_run_stopped(FLOW, "run-1", "completed")
    followup.on_run_stopped(FLOW, "run-1", "completed")          # the same stop told twice
    assert woken.calls == [{"run_id": "run-1", "reason": "completed", "number": 1, "limit": 3, "chat": CHAT}]
    row = followup.get(FLOW)
    assert (row["state"], row["wakes_used"], row["last_wake_ai_run_id"]) == ("done", 1, "ai-wake-1")


def test_woken_call_keeps_the_count_and_a_user_call_starts_over(woken):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller())
    followup.on_run_stopped(FLOW, "run-1", "error")
    followup.arm(caller(ai_run_id="ai-wake-1"))                  # the woken call ran the card again
    assert followup.get(FLOW)["wakes_used"] == 1
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert [c["number"] for c in woken.calls] == [1, 2]
    followup.arm(caller(ai_run_id="ai-user-2"))                  # the user's own call
    assert followup.get(FLOW)["wakes_used"] == 0


def test_woken_call_that_starts_nothing_ends_the_edit_once(woken):
    """seq 26: the woken call's start ran nothing, and 1회 편집 stayed open for 8 minutes."""
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    followup.arm(caller())
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert len(woken.calls) == 1
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)          # the woken call's own edit-once claim
    woken.store.running = False
    assert followup.arm(caller(ai_run_id="ai-wake-1")) is False
    assert followup.get(FLOW)["state"] == "done"
    assert mode() == "read_only"


def test_spent_count_wakes_nobody_and_edit_once_goes_back_to_read(woken):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    save_limit(1)
    followup.arm(caller())
    followup.on_run_stopped(FLOW, "run-1", "error")
    assert mode() == "edit_once"                                 # the start stub claimed nothing; a real call would
    followup.arm(caller(ai_run_id="ai-wake-1"))
    followup.on_run_stopped(FLOW, "run-1", "error")
    assert len(woken.calls) == 1
    assert followup.get(FLOW)["state"] == "done"
    assert mode() == "read_only"


def test_off_wakes_nobody(woken):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    save_limit(0)
    followup.arm(caller())
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert woken.calls == []
    assert mode() == "edit"


def test_user_turned_to_read_during_the_run(woken):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller())
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert woken.calls == []
    followup.arm(caller(source_access="read"))
    assert followup.get(FLOW)["state"] == "done"


def test_run_working_again_gives_the_wake_up_back(woken):
    access.upsert(USER, PROJECT, FLOW, "edit", T0)
    followup.arm(caller())
    woken.state["idle"] = False
    followup.on_run_stopped(FLOW, "run-1", "merge_conflict")
    row = followup.get(FLOW)
    assert (row["state"], row["wakes_used"], woken.calls) == ("armed", 0, [])
    woken.state["idle"] = True
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert [c["reason"] for c in woken.calls] == ["completed"]


def test_refused_start_is_retried_then_given_up(woken, monkeypatch):
    access.upsert(USER, PROJECT, FLOW, "read_only", T0)
    followup.arm(caller())
    tries = []

    class Busy(Exception):
        status_code = 409                                         # e.g. the starting call still holds the chat

    def refused(*_a, **_kw):
        tries.append(1)
        raise Busy()

    monkeypatch.setattr(followup, "start_chat", refused)
    monkeypatch.setattr(followup, "START_ATTEMPTS", 3)
    followup.on_run_stopped(FLOW, "run-1", "completed")
    assert len(tries) == 3
    row = followup.get(FLOW)
    assert (row["state"], row["wakes_used"]) == ("done", 0)
    assert mode() == "read_only"


def test_wake_section_says_why_and_stays_quiet():
    text = followup.wake_section(FLOW, "run-1", "error", 2, 3)
    assert "오류 (error)" in text and "2/3" in text
    assert "깨어났습니다" in text                                  # only as the thing not to write
    assert followup.wake_section(FLOW, "run-1", "hold", 1, 3, "en").startswith("## Called again")


def _template_chat_mention(materials):
    """A compact (template) chat mention as ``build_conversation_mention`` hands it to the AI run: text + record."""
    from flowgate.ai.prompt import terminal_prompt
    from flowgate.ai.prompt.blocks.mention import render_body
    from flowgate.interaction.help import loader

    asset, _, _ = loader.load_mention("chat.edit_once", "ko")
    spec, routes = loader.definition("mention/chat.edit_once"), loader.read_json("routes")
    task = terminal_prompt.specification("chat", "ko", can_write=True)
    values = {name: "value-" + name for name in spec["required"]}
    values.update(base_url="https://example.invalid/api/v1", materials=materials, task_block=terminal_prompt.render(task))
    values.pop("workspace", None)
    task["mention"] = {"template": asset["body"], "spec": spec, "values": values, "routes": routes}
    task["placement"] = "first"
    return terminal_prompt._with_spec(render_body(asset["body"], spec, values, routes), task)


def test_woken_call_prompt_keeps_the_wake_section(monkeypatch):
    """The provider handoff renders a template mention again from its record: the wake section must be in it."""
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.prompt import invoke_mention, terminal_prompt
    from flowgate.ai.prompt.blocks import mention as mention_blocks
    from flowgate.flow.graph.engine.nodes import ai_node_starter
    from flowgate.workspace.conversation.media.image_delivery import ConversationMention

    image_context = {"conversation_id": CHAT, "after_seq": 0, "locale": "ko"}
    monkeypatch.setattr(settings, "flow_provider_for_run", lambda *a: "p1")
    monkeypatch.setattr(ai_node_starter, "api_base_url", lambda *a: "https://example.invalid/api/v1")
    monkeypatch.setattr(token_service, "inspect_for_replay", lambda raw: {"token_id": "tok-1"})
    monkeypatch.setattr(ai_invoke_service, "resolve_pinned_provider_name", lambda *a: "AI")
    monkeypatch.setattr(invoke_mention, "build_conversation_mention", lambda **kw: ConversationMention(
        _template_chat_mention("## 사용자 질의 방침\n원문 {{token}}"), image_context))
    built = {}

    def start_run(**kw):
        built["mention"] = kw["mention_builder"]("raw-token", "/scratch")
        return {"run_id": "ai-wake-1"}

    monkeypatch.setattr(ai_invoke_service, "start_run", start_run)
    row = {"group_id": FLOW, "project_id": PROJECT, "user_id": USER, "chat_doc_id": CHAT}
    assert followup.start_chat(row, "run-7", "error", 2, 3) == "ai-wake-1"
    text = built["mention"]
    assert text.image_context is image_context
    cli = terminal_prompt.finalize(mention_blocks.provider_prompt(text, "현재 작업 디렉터리"))   # worker CLI path
    messages = [{"role": "user", "content": mention_blocks.provider_prompt(text, None)}]        # worker API path
    terminal_prompt.finalize_messages(messages)
    for prompt in (cli, messages[0]["content"]):
        assert prompt.startswith("## 지금 할 일\n")
        assert "## 카드 실행이 멈춰서 다시 부른 호출" in prompt
        assert "실행 run-7" in prompt and "후속 처리 2/3회째" in prompt
        assert prompt.index("## 카드 실행이 멈춰서") < prompt.index("## 사용자 질의 방침\n원문 {{token}}")
    assert "현재 작업 디렉터리" in cli


def test_wake_section_goes_in_front_of_a_legacy_mention():
    assert followup.with_wake_section("## Conversation\nbody", "## 카드 실행이 멈춰서 다시 부른 호출") == (
        "## 카드 실행이 멈춰서 다시 부른 호출\n\n## Conversation\nbody")


# ── the settlement's port ──────────────────────────────────────────────────

def test_port_calls_the_handler_and_swallows_its_failure(monkeypatch):
    seen = []
    run_stop_hooks.register(lambda *a: seen.append(a))
    try:
        run_stop_hooks.stopped(FLOW, "run-1", "completed")
        run_stop_hooks.register(lambda *a: 1 / 0)
        run_stop_hooks.stopped(FLOW, "run-1", "completed")
    finally:
        run_stop_hooks.register(None)
    assert seen == [(FLOW, "run-1", "completed")]


@pytest.mark.parametrize("reason,told", [("completed", True), ("error", True), ("needs_intervention", True),
                                         ("gate_publish", False), ("stopped", False)])
def test_settle_tells_stops_except_publish_and_stop(monkeypatch, reason, told):
    from flowgate.flow.graph.run.execution import settle
    seen = []
    monkeypatch.setattr(run_stop_hooks, "stopped", lambda *a: seen.append(a))
    settle._tell_stopped(SimpleNamespace(flow_id=FLOW, run_id="run-1"), reason)
    assert seen == ([(FLOW, "run-1", reason)] if told else [])
