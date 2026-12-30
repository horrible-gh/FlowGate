"""The mode the chat buttons show agrees with the token of an answering or woken call."""
import pytest

from flowgate.interaction.chat.runtime import card_followup
from testkit import wait
from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)

MODES = ("read_only", "execute", "edit", "edit_once")
SHOWN = {
    "answering": MODES,
    "cancelled": ("read_only", "execute", "edit", "read_only"),
    "woken": MODES,
}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("state", SHOWN)
def test_the_mode_shown_is_what_the_call_may_do(world, live_chat, screen, state, mode):
    world.save(mode)
    if state in ("answering", "cancelled"):
        run = live_chat(world.flow, world.chat, mode=mode)
        token_id = run.record["token_id"]
        if state == "cancelled":
            assert run.cancel().status_code == 200
            assert may(token_id) == ("read", None)
            token_id = None
    elif mode == "edit_once":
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
        assert issued["card_read"] is False
    assert may(token_id) == MAY[shown]
