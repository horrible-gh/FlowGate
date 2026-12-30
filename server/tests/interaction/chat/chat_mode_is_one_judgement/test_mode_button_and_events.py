"""A button pressed during card work sets the next grant; mode changes are announced."""
import pytest

from flowgate.flow.graph.store import run_store
from flowgate.interaction.chat.runtime import card_followup
from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)

EVENT = "chat_source_mode_changed"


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
