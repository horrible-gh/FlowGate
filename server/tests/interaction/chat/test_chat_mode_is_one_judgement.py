"""The mode the chat buttons show and the grant a chat call gets are one judgement, whatever goes on in the Flow: the
settings answer is compared with what the server lets the call's token do. An edit-once goes on with the work of the
cards its call ran, and every end of that work, or a button pressed meanwhile, ends it for good."""
import pytest

from flowgate.flow.graph.store import run_store
from flowgate.interaction.chat.runtime import card_followup
from testkit import wait
from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)

EVENT = "chat_source_mode_changed"
MODES = ("read_only", "execute", "edit", "edit_once")
# The mode shown for each saved mode (the columns of MODES), by what goes on in the Flow.
SHOWN = {
    "no card": ("read_only", "execute", "edit", "edit_once"),
    "running": ("read_only", "read_only", "read_only", "read_only"),
    "paused": ("read_only", "read_only", "read_only", "read_only"),
    "stopping": ("read_only", "read_only", "read_only", "read_only"),
    "stopped": ("read_only", "execute", "edit", "edit_once"),
    "answering": ("read_only", "execute", "edit", "edit_once"),
    "cancelled": ("read_only", "execute", "edit", "read_only"),
    "woken": ("read_only", "execute", "edit", "edit_once"),
}
CARD_STATUS = {"running": "running", "paused": "paused", "stopping": "stopping", "stopped": "idle"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("state", SHOWN)
def test_the_mode_shown_is_what_the_call_may_do(world, live_chat, screen, state, mode):
    world.save(mode)
    token_id = None
    if state in CARD_STATUS:
        world.cards(CARD_STATUS[state])
    elif state in ("answering", "cancelled"):
        run = live_chat(world.flow, world.chat, mode=mode)
        token_id = run.record["token_id"]
        if state == "cancelled":
            assert run.cancel().status_code == 200
            assert may(token_id) == ("read", None)
            token_id = None                                # the next message is what the buttons speak of
    elif state == "woken":
        if mode == "edit_once":
            assert world.edit_once_ran_cards() is True
            token_id = token_of(world.cards_stop())
        else:
            world.executor.hold()
            token_id = token_of(card_followup.start_chat(world.wake_row(), "run-7", "error", 1, 3))
            wait.until(lambda: world.executor.calls, timeout=30, message="the woken call never reached the AI")

    shown = screen()

    assert shown == SHOWN[state][MODES.index(mode)]
    if token_id is None:
        issued = world.issue(shown)
        token_id = issued["token_id"]
        # A call the cards made a read call says so, also when the screen showed read for that reason.
        assert issued["card_read"] is (state in ("running", "paused", "stopping") and mode != "read_only")
    assert may(token_id) == MAY[shown]


@pytest.mark.parametrize("open_chat", [True, False])
@pytest.mark.parametrize("mode", MODES)
def test_the_answer_says_whether_a_card_is_why_read_is_shown(world, client, screen, mode, open_chat):
    where = {"project_id": world.flow["project_id"], "group_id": world.flow["group_id"]}
    if open_chat:
        where["chat_doc_id"] = world.chat["doc_id"]

    def held():
        return client.get("/api/v1/me/chat-settings", params=where).json()["source_access_held_by_card"]

    world.save(mode)
    assert held() is False
    for status in ("running", "paused", "stopping"):
        world.cards(status)
        assert held() is (mode != "read_only")

    world.cards("idle")
    assert held() is False
    world.cards("running")
    screen("read_only")                                          # the eye pressed: read is the user's own mode now
    assert held() is False


def test_an_edit_once_lasts_until_the_work_of_its_cards_ends(world, screen):
    assert world.edit_once_ran_cards() is True
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]

    first = world.cards_stop()
    assert screen() == "edit_once" and may(token_of(first)) == MAY["edit_once"]

    assert world.runs_cards(token_of(first), first) is True      # it runs the cards again: the edit-once goes on
    world.cards("paused")                                        # the end of the call does not settle paused cards
    world.answered(first)
    assert screen() == "read_only"
    second = world.cards_stop()
    assert screen() == "edit_once" and may(token_of(second)) == MAY["edit_once"]

    world.answered(second)                                       # it ran no cards: the work is done
    assert screen() == "read_only" and may(token_of(second)) == MAY["read_only"]
    assert may(world.issue()["token_id"]) == MAY["read_only"] and world.saved() == "read_only"


def test_an_edit_once_that_ran_no_cards_ends_with_its_answer(world, live_chat, screen):
    run = live_chat(world.flow, world.chat, mode="edit_once")
    assert screen() == "edit_once"

    run.finish()

    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


@pytest.mark.parametrize("pressed", ["read_only", "execute", "edit"])
def test_a_button_pressed_while_the_cards_work_decides_from_then_on(world, screen, pressed):
    assert world.edit_once_ran_cards() is True

    assert screen(pressed) == "read_only"                        # the cards still work
    woken = world.cards_stop()

    assert screen() == pressed and may(token_of(woken)) == MAY[pressed]


def test_the_eye_pressed_while_the_woken_call_answers_stays(world, screen):
    assert world.edit_once_ran_cards() is True
    woken = world.cards_stop()

    assert screen("read_only") == "read_only"

    assert may(token_of(woken)) == MAY["read_only"]
    world.runs_cards(token_of(woken), woken)
    assert card_followup.get(world.flow["group_id"])["armed_mode"] == "edit"      # the saved mode decides
    world.cards("idle")
    world.answered(woken)
    assert screen() == "read_only"


def test_the_cards_stopped_by_the_user_end_the_edit_once(world, client, screen):
    assert world.edit_once_ran_cards() is True

    assert client.post(f"/api/v1/runs/{world.run_id}/stop", json={}).status_code in (200, 202)

    wait.until(lambda: card_followup.get(world.flow["group_id"])["armed_mode"] == "edit", timeout=30,
               message="the stop left the edit-once open")
    world.cards("idle")
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


def test_a_cancelled_woken_call_ends_the_edit_once(world, client, screen):
    assert world.edit_once_ran_cards() is True
    woken = world.cards_stop()
    assert world.runs_cards(token_of(woken), woken) is True

    assert client.post(f"/api/v1/ai-invoke/{woken}/cancel").status_code == 200

    world.cards("idle")
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


def test_no_wake_up_left_keeps_no_edit_once(world, client, screen):
    assert client.patch("/api/v1/me/chat-settings", json={"card_followup_limit": 0}).status_code == 200

    assert world.edit_once_ran_cards() is False

    world.cards("idle")
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


def test_a_wake_up_that_fails_ends_the_edit_once(world, screen, wake_up):
    wake_up.fails()
    assert world.edit_once_ran_cards() is True
    world.cards("idle")
    card_followup.on_run_stopped(world.flow["group_id"], world.run_id, "error")

    wake_up.goes_on()
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


def test_the_screens_hear_when_the_cards_take_and_leave_the_flow(world, screen, event_sink):
    world.save("edit")
    event_sink.subscribe(world.user["user_id"])

    def told():
        """The mode signals since the last look."""
        heard = [event for event in event_sink.drain() if event.event_type == EVENT]
        event_sink.received.clear()
        return heard

    world.cards("idle")
    told()

    assert run_store.set_run_status(world.run_id, "idle", "running") == 1
    assert told() and screen() == "read_only"

    assert run_store.set_run_status(world.run_id, "running", "idle", "error") == 1
    assert told() and screen() == "edit"
