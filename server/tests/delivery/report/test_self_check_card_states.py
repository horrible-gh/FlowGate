"""The Self-check row of a card and its controls on real runs: display states, allowed and refused controls."""
import pytest

from testkit.seed import delivery_report


def status_url(flow, node_key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/self-check"


def control_url(flow, node_key, run_id, action):
    return f"{status_url(flow, node_key)}/runs/{run_id}/{action}"


def code_of(response):
    return response.json()["error"]["code"]


def test_a_run_inside_its_time_is_not_shown(client, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running")

    response = client.get(status_url(flow, card))

    assert response.status_code == 200
    verification = response.json()["verification"]
    assert verification["visible"] is False and verification["state"] == "hidden" and verification["actions"] == []
    assert verification["run"]["self_check_run_id"] == run["self_check_run_id"]


def test_a_run_past_its_time_offers_the_force_stop(client, clock, flow, tr, card):
    delivery_report.card_run(flow, tr, card, "running")

    response = client.get(status_url(flow, card))

    verification = response.json()["verification"]
    assert verification["visible"] is True and verification["state"] == "overdue"
    assert verification["actions"] == ["force_stop"]


def test_a_stop_that_did_not_end_the_run_offers_mark_ended(client, clock, flow, tr, card):
    delivery_report.card_run(flow, tr, card, "running", cancel_requested=True)

    verification = client.get(status_url(flow, card)).json()["verification"]

    assert verification["state"] == "stop_failed"
    assert verification["actions"] == ["force_stop", "mark_ended"]


def test_a_waiting_run_behind_an_overdue_run_names_the_holder(client, clock, flow, tr, two_cards):
    waiting_card, holder_card = two_cards
    delivery_report.card_run(flow, tr, holder_card, "running")
    delivery_report.card_run(flow, tr, waiting_card, "queued")

    verification = client.get(status_url(flow, waiting_card)).json()["verification"]

    assert verification["state"] == "waiting" and verification["actions"] == ["cancel_waiting"]
    assert verification["blocker"]["node_key"] == holder_card and verification["blocker"]["flow_id"] == flow["group_id"]


def test_a_waiting_run_is_cancelled_and_a_repeat_says_the_same(client, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "queued")
    url = control_url(flow, card, run["self_check_run_id"], "cancel-waiting")

    first = client.post(url)
    again = client.post(url)

    for response in (first, again):
        assert response.status_code == 200, response.json()
        verification = response.json()["verification"]
        assert verification["state"] == "cancelled" and verification["run"]["status"] == "cancelled"
    assert client.get(status_url(flow, card)).json()["verification"]["state"] == "hidden"


def test_cancel_waiting_of_a_run_that_started_is_refused(client, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running")

    response = client.post(control_url(flow, card, run["self_check_run_id"], "cancel-waiting"))

    assert response.status_code == 409 and code_of(response) == "selfcheck_not_waiting"


def test_force_stop_of_a_run_that_is_still_waiting_is_refused(client, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "queued")

    response = client.post(control_url(flow, card, run["self_check_run_id"], "force-stop"))

    assert response.status_code == 409 and code_of(response) == "selfcheck_not_running"


def test_mark_ended_of_a_run_nobody_asked_to_stop_is_refused(client, clock, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running")

    response = client.post(control_url(flow, card, run["self_check_run_id"], "mark-ended"))

    assert response.status_code == 409 and code_of(response) == "selfcheck_mark_ended_not_applicable"


def test_mark_ended_of_a_run_inside_its_time_is_refused(client, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running", cancel_requested=True)

    response = client.post(control_url(flow, card, run["self_check_run_id"], "mark-ended"))

    assert response.status_code == 409 and code_of(response) == "selfcheck_mark_ended_not_applicable"


def test_mark_ended_of_an_unstoppable_run_ends_it_for_good(client, clock, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running", cancel_requested=True)
    url = control_url(flow, card, run["self_check_run_id"], "mark-ended")

    response = client.post(url)
    again = client.post(url)

    assert response.status_code == 200, response.json()
    verification = response.json()["verification"]
    assert verification["state"] == "stopped" and verification["run"]["status"] == "cancelled"
    assert client.get(status_url(flow, card)).json()["verification"]["state"] == "hidden"
    assert again.status_code == 409 and code_of(again) == "selfcheck_mark_ended_not_applicable"


@pytest.mark.parametrize("action", ["force-stop", "cancel-waiting", "mark-ended"])
def test_a_control_naming_the_run_of_another_card_is_not_found(client, flow, tr, two_cards, action):
    first, second = two_cards
    run = delivery_report.card_run(flow, tr, second, "queued")

    response = client.post(control_url(flow, first, run["self_check_run_id"], action))

    assert response.status_code == 404 and code_of(response) == "selfcheck_run_not_found"


def test_force_stop_of_a_run_whose_owner_cannot_be_proved_reports_it_as_not_stopped(client, clock, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running")

    response = client.post(control_url(flow, card, run["self_check_run_id"], "force-stop"))

    assert response.status_code == 200, response.json()
    verification = response.json()["verification"]
    assert verification["state"] == "stop_failed" and verification["actions"] == ["force_stop", "mark_ended"]
    assert verification["run"]["status"] == "running"


def test_force_stop_of_a_run_whose_owner_is_gone_ends_it(client, clock, flow, tr, card):
    run = delivery_report.card_run(flow, tr, card, "running", owner="dead")

    response = client.post(control_url(flow, card, run["self_check_run_id"], "force-stop"))

    assert response.status_code == 200, response.json()
    verification = response.json()["verification"]
    assert verification["state"] == "stopped" and verification["run"]["status"] == "cancelled"
    assert client.get(status_url(flow, card)).json()["verification"]["state"] == "hidden"
