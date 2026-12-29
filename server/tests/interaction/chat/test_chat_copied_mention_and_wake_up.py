"""A copied chat mention, whose AI works outside FlowGate, never does more than the buttons of its conversation show: a
card that takes the Flow and a read answer take it back to reading for good. The edit-once whose cards stopped belongs
to the conversation that ran them and to the call their stop wakes, to nothing else."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.graph.store import run_store
from testkit import seed, wait
from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)


@pytest.mark.parametrize("mode", ["execute", "edit", "edit_once"])
def test_a_card_that_takes_the_flow_takes_a_copied_mention_back_to_reading_for_good(world, screen, mode):
    world.cards("idle")
    world.save(mode)
    copied = world.issue()["token_id"]
    assert screen() == mode and may(copied) == MAY[mode]

    world.card_starts()

    assert screen() == "read_only" and may(copied) == MAY["read_only"]
    assert may(world.issue()["token_id"]) == MAY["read_only"]

    assert run_store.set_run_status(world.run_id, "running", "idle", "error") == 1

    # The saved mode is for the calls made from now on; the edit-once was taken by the copied mention.
    after = "read_only" if mode == "edit_once" else mode
    assert screen() == after and may(world.issue()["token_id"]) == MAY[after]
    assert may(copied) == MAY["read_only"]


def test_a_read_answer_takes_the_copied_mentions_of_its_conversation_back_to_reading(world, live_chat, screen):
    world.save("edit_once")
    before = world.issue()["token_id"]
    assert screen() == "edit_once" and may(before) == MAY["edit_once"]

    run = live_chat(world.flow, world.chat, keep_settings=True)            # the edit-once is taken: this call reads

    assert screen() == "read_only" and may(before) == MAY["read_only"]
    assert screen("edit") == "read_only"                                   # waits for the answer to end
    during = world.issue()["token_id"]
    assert screen() == "read_only" and may(during) == MAY["read_only"]

    run.finish()

    assert screen() == "edit" and may(world.issue()["token_id"]) == MAY["edit"]
    assert may(before) == may(during) == MAY["read_only"]


def test_an_awaited_wake_up_gives_no_other_conversation_the_edit_once(world, live_chat, screen, wake_up):
    wake_up.waits()
    other = seed.conversations.create_conversation(world.flow, world.user, title="Another chat")

    def shown(chat_doc_id):
        return token_service.next_chat_mode(world.user["user_id"], world.flow["project_id"], world.flow["group_id"],
                                            chat_doc_id)

    assert screen() == shown(world.chat["doc_id"]) == "edit_once"
    assert shown(other["doc_id"]) == shown(None) == "read_only"

    copied = world.issue(chat=other)
    called = live_chat(world.flow, other, keep_settings=True)

    assert may(copied["token_id"]) == MAY["read_only"] and copied["edit_once_carried"] is False
    assert may(called.record["token_id"]) == MAY["read_only"]


def test_a_failed_wake_up_leaves_no_edit_right_behind(world, screen, wake_up):
    wake_up.waits()
    copied = world.issue()["token_id"]
    assert screen() == "edit_once" and may(copied) == MAY["edit_once"]

    wake_up.fails()
    wake_up.goes_on()

    wait.until(lambda: may(copied) == MAY["read_only"], timeout=30, message="the copied mention still edits")
    assert screen() == "read_only" and may(world.issue()["token_id"]) == MAY["read_only"]


def test_the_woken_call_takes_the_edit_once_over_from_a_mention_copied_meanwhile(world, screen, wake_up):
    wake_up.waits()
    copied = world.issue()["token_id"]
    world.executor.hold()

    woken = wake_up.goes_on()

    assert screen() == "edit_once" and may(token_of(woken)) == MAY["edit_once"]
    assert may(copied) == MAY["read_only"] and may(world.issue()["token_id"]) == MAY["read_only"]
    world.answered(woken)
    assert screen() == "read_only"
