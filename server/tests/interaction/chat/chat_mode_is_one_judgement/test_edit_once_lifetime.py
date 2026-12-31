"""An edit-once lasts for its card work and ends on completion, cancellation or a failed wake."""
from flowgate.interaction.chat.runtime import card_followup
from testkit import wait
from testkit.fakes.chat_card_work import (  # noqa: F401 -- fixtures
    MAY, agent_pepper_restored, ai_starts, may, screen, token_of, wake_up, wakes_at_once, world)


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
