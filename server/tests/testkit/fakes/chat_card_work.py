"""A Flow whose chat runs its cards, for the tests of the mode the chat shows and of what its calls may do.

``world`` (:class:`World`) saves the user's mode, copies mentions, works and stops the Flow's cards and answers the
calls their stop wakes; ``screen`` is the mode buttons of the open chat. ``wake_up`` stands in for the start of a woken
call: it fails, or waits until the test lets it go on. ``wakes_at_once`` drops the pause before a wake-up.
"""
from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import chat_mode
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import runtime
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.flow.graph.store import run_store
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.interaction.chat.repository import user_chat_source_access
from flowgate.interaction.chat.runtime import card_followup
from testkit import seed, wait
from testkit.fakes.flow_graph import ai_starts  # noqa: F401 -- fixture of world
from testkit.seed import flow_card, flow_card_review

# What each mode shown lets the AI do: (what the source tools let the token do, its command access).
MAY = {"read_only": ("read", None), "execute": ("read", "execute"), "edit": ("read_write", None),
       "edit_once": ("read_write", None)}


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a chat run may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture(autouse=True)
def wakes_at_once(monkeypatch):
    monkeypatch.setattr(card_followup, "SETTLE_GRACE_SEC", 0)


@pytest.fixture
def screen(client, flow, chat):
    """The mode buttons of the open chat: ``screen()`` reads the mode shown, ``screen(mode)`` presses one of them."""
    where = {"project_id": flow["project_id"], "group_id": flow["group_id"], "chat_doc_id": chat["doc_id"]}

    def use(press=None):
        path = "/api/v1/me/chat-settings"
        answer = (client.get(path, params=where) if press is None
                  else client.patch(path, params=where, json={"source_access_mode": press}))
        assert answer.status_code == 200, answer.text
        return answer.json()["settings"]["source_access_mode"]

    return use


@pytest.fixture
def world(flow, chat, admin_user, storage_root, ai_starts, ai_executor, live_chat):  # noqa: F811
    """The Flow, its chat and what happens to its cards (``live_chat`` ends every call left at the end)."""
    seed.providers.register_provider()
    return World(flow, chat, admin_user, ai_executor)


class World:
    def __init__(self, flow, chat, user, executor):
        self.flow, self.chat, self.user, self.executor = flow, chat, user, executor
        self.run_id = None

    def save(self, mode):
        flow_card.chat_mode(self.user, self.flow, mode)

    def cards(self, status):
        """The Flow's Graph run (a person's card is open in it) is ``status`` now."""
        if self.run_id is None:
            self.run_id = flow_card_review.person_card_run(self.flow, self.user)["run_id"]
        get_store()._execute("UPDATE graph_runs SET status = ?, idle_reason = NULL WHERE run_id = ?",
                             [status, self.run_id])

    def card_starts(self):
        """The Flow's cards go to work as the run service says it, which the chats are told."""
        if self.run_id is None:
            self.cards("idle")
        assert run_store.set_run_status(self.run_id, "idle", "running") == 1

    def issue(self, shown=None, chat=None):
        """The token of a mention copied in the conversation (no AI run)."""
        return token_service.issue(
            project=self.flow["project_id"], group_id=self.flow["group_id"], action_scope="chat",
            doc_ref=(chat or self.chat)["doc_id"], issued_to=self.user["user_id"], client_source_access_mode=shown)

    def runs_cards(self, token_id, ai_run_id="run-own"):
        """The chat call of ``token_id`` starts the Flow's cards; whether their stop calls the chat again."""
        self.cards("running")
        return card_followup.arm(SimpleNamespace(
            scope=SimpleNamespace(user_id=self.user["user_id"], project_id=self.flow["project_id"],
                                  ai_run_id=ai_run_id),
            token=db_tokens.get_by_id(token_id), chat_doc_id=self.chat["doc_id"],
            group={"group_id": self.flow["group_id"]}))

    def edit_once_ran_cards(self):
        """An edit-once call ran the cards and gave its answer; the cards work now."""
        self.save("edit_once")
        token_id = self.issue()["token_id"]
        user_chat_source_access.commit(
            self.user["user_id"], self.flow["project_id"], self.flow["group_id"], token_id, now_iso())
        wakes = self.runs_cards(token_id)
        token_service.end_chat_run({"token_id": token_id})
        return wakes

    def cards_stop(self):
        """The cards stop by themselves; returns the AI run of the chat call that wakes, held while it answers."""
        self.executor.hold()
        before = len(self.executor.calls)
        self.cards("idle")
        card_followup.on_run_stopped(self.flow["group_id"], self.run_id, "needs_intervention")
        wait.until(lambda: len(self.executor.calls) > before, timeout=30, message="the cards' stop woke no chat call")
        return self.executor.calls[-1]["run"]["run_id"]

    def answered(self, ai_run_id):
        self.executor.release()
        wait.until(lambda: not runtime.is_run_live(ai_run_id), timeout=30, message="the woken call did not end")

    def saved(self):
        return user_chat_source_access.resolve_source_access_mode(
            self.user["user_id"], self.flow["project_id"], self.flow["group_id"])

    def wake_row(self):
        return {"group_id": self.flow["group_id"], "project_id": self.flow["project_id"],
                "user_id": self.user["user_id"], "chat_doc_id": self.chat["doc_id"]}


def may(token_id):
    """What the source tools and the command gate let the token do now, whatever it was issued with."""
    token = db_tokens.get_by_id(token_id)
    return tool_registry.kind_for_token(token)[0], chat_mode.command_access(token)


def token_of(ai_run_id):
    return get_store()._fetch_one("SELECT token_id FROM tokens WHERE ai_run_id = ?", [ai_run_id])["token_id"]


class WakeUp:
    """The start of the call a stopped card run wakes."""

    def __init__(self, world, start):
        self._world, self._start = world, start
        self._go_on = threading.Event()
        self._go_on.set()

    def __call__(self, *args, **named):
        assert self._go_on.wait(60)
        return self._start(*args, **named)

    def fails(self):
        def start(*_args, **_named):
            raise RuntimeError("no AI")

        self._start = start

    def waits(self):
        """An edit-once ran cards, they stopped, and the chat is about to be called."""
        self._go_on.clear()
        assert self._world.edit_once_ran_cards() is True
        self._world.cards("idle")
        card_followup.on_run_stopped(self._world.flow["group_id"], self._world.run_id, "error")
        assert self.row()["state"] == "waking"

    def goes_on(self):
        """The awaited call starts, or fails to; returns the AI run it started."""
        self._go_on.set()
        wait.until(lambda: self.row()["state"] == "done", timeout=30, message="the wake-up was never settled")
        return self.row()["last_wake_ai_run_id"]

    def row(self):
        return card_followup.get(self._world.flow["group_id"])


@pytest.fixture
def wake_up(world, monkeypatch):
    start = WakeUp(world, card_followup.start_chat)
    monkeypatch.setattr(card_followup, "start_chat", start)
    yield start
    if not start._go_on.is_set():
        start.fails()                                  # nothing is called after the test
        start.goes_on()
