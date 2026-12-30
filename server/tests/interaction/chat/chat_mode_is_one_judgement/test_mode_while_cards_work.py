"""The saved chat mode and its token agree while cards are idle or working."""
import pytest

from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)

MODES = ("read_only", "execute", "edit", "edit_once")
CARD_STATUS = {"no card": None, "running": "running", "paused": "paused", "stopping": "stopping", "stopped": "idle"}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("state", CARD_STATUS)
def test_the_mode_shown_is_what_the_call_may_do(world, live_chat, screen, state, mode):
    world.save(mode)
    status = CARD_STATUS[state]
    if status is not None:
        world.cards(status)

    shown = screen()
    held = state in ("running", "paused", "stopping")
    assert shown == ("read_only" if held else mode)
    issued = world.issue(shown)
    assert issued["card_read"] is (held and mode != "read_only")
    assert may(issued["token_id"]) == MAY[shown]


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
