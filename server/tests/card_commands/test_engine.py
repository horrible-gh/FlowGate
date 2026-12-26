import pytest

from flowgate.card_commands import engine, repository, runner, service

from testkit.fakes import infra_db
from testkit.seed import card_commands

GRAPH_RUN = "run_graph_1"


def runs_of(client, flow_id, card) -> list[dict]:
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{card}/command-runs")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def test_recover_closes_a_run_a_dead_server_left_as_interrupted(client, flow, flow_id, card):
    left = card_commands.left_running(flow, card)

    closed = engine.recover()

    assert closed == 1
    run = runs_of(client, flow_id, card)[0]
    assert (run["command_run_id"], run["status"], run["stopped_at"]) == (left["command_run_id"], "interrupted", None)
    assert run["finished_at"]


def test_recover_fails_the_running_command_and_skips_the_pending_ones(client, flow, flow_id, card):
    card_commands.left_running(flow, card, commands=("python ok.py", "python ok.py", "python ok.py"))

    engine.recover()

    first, second, third = runs_of(client, flow_id, card)[0]["results"]
    assert (first["status"], first["error_code"], first["output_tail"]) == (
        "failed", "command_interrupted", runner.INTERRUPTED_TEXT)
    assert (second["status"], third["status"]) == ("skipped", "skipped")


def test_recover_keeps_the_commands_that_already_succeeded(client, flow, flow_id, card):
    card_commands.left_running(flow, card, first_running=False)

    engine.recover()

    first, second = runs_of(client, flow_id, card)[0]["results"]
    assert (first["status"], second["status"]) == ("succeeded", "skipped")


def test_recover_without_a_left_run_closes_nothing(client, flow, flow_id, card):
    assert engine.recover() == 0
    assert runs_of(client, flow_id, card) == []


def test_recover_frees_the_card_for_a_new_run(client, flow, flow_id, card):
    card_commands.left_running(flow, card)
    engine.recover()

    response = client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": []})

    assert response.status_code == 200, response.text


def test_recover_ends_the_run_once_and_leaves_a_closed_run_alone(client, flow, flow_id, card):
    card_commands.left_running(flow, card)
    engine.recover()
    before = runs_of(client, flow_id, card)

    assert engine.recover() == 0
    assert runs_of(client, flow_id, card) == before


def test_cancel_left_requests_finds_no_queue_request_for_a_run_that_never_queued(flow, card):
    card_commands.left_running(flow, card)

    assert engine.cancel_left_requests() == 0


def test_cancel_left_requests_cancels_a_waiting_request_and_never_fences_a_live_claim(flow, card, tmp_path):
    run_id = card_commands.left_running(flow, card)["command_run_id"]
    waiting = card_commands.queue_request(run_id, tmp_path)
    other_server = card_commands.queue_request(run_id, tmp_path, owner="other-server#claim")
    this_server = card_commands.queue_request(run_id, tmp_path, owner=card_commands.this_server_owner())

    assert engine.cancel_left_requests() == 3

    assert card_commands.request_of(waiting["run_id"])["status"] == "cancelled"
    for claimed in (other_server, this_server):
        row = card_commands.request_of(claimed["run_id"])
        assert row["status"] == "running"
        assert row["cancel_requested"]
        assert row["lease_owner"] == claimed["lease_owner"]


@pytest.mark.parametrize("asked_by", ["discard", "stop"])
def test_commands_another_connection_claimed_since_are_asked_to_end_on_their_latest_row(store, flow, flow_id, card,
                                                                                        tmp_path, asked_by):
    run_id = card_commands.left_running(flow, card, graph_run_id=GRAPH_RUN)["command_run_id"]
    waiting = card_commands.queue_request(run_id, tmp_path)
    claimed = card_commands.queue_request(run_id, tmp_path, owner="other-server#claim")

    with infra_db.mysql_rules(store) as sent, store.transaction():
        asked = engine.ask_cancel_card(flow_id, card) if asked_by == "discard" else engine.ask_cancel(GRAPH_RUN)

    # MariaDB gives up a transaction that locks a row changed since its first read, unless the setting is off.
    latest = slice(sent.index("SET SESSION innodb_snapshot_isolation = OFF"),
                   sent.index("SET SESSION innodb_snapshot_isolation = ON"))
    written = [text for text in sent if text.startswith("UPDATE ")]
    assert any("command_runs" in text for text in written)
    assert [text for text in sent[latest] if text.startswith("UPDATE ")] == written
    assert set(asked) == {waiting["run_id"], claimed["run_id"]}
    assert card_commands.request_of(waiting["run_id"])["status"] == "cancelled"
    going_on = card_commands.request_of(claimed["run_id"])
    assert (going_on["status"], bool(going_on["cancel_requested"])) == ("running", True)


def test_working_is_true_only_while_a_run_of_the_graph_run_goes_on(flow, card):
    assert engine.working(GRAPH_RUN) is False
    card_commands.left_running(flow, card, graph_run_id=GRAPH_RUN)

    assert engine.working(GRAPH_RUN) is True
    assert engine.working("run_another") is False
    engine.recover()
    assert engine.working(GRAPH_RUN) is False


def test_wire_of_a_card_without_commands_has_no_first_command(flow, flow_id, card):
    assert engine.wire(flow_id, card) == {"count": 0, "first": None, "last_run": None}


def test_wire_counts_the_commands_and_shows_the_last_run(client, flow, flow_id, card, put_commands):
    put_commands([{"command": "python ok.py"}, {"command": "python fail.py"}])
    left = card_commands.left_running(flow, card)

    wire = engine.wire(flow_id, card)

    assert (wire["count"], wire["first"]) == (2, "python ok.py")
    assert (wire["last_run"]["command_run_id"], wire["last_run"]["status"], wire["last_run"]["current"]) == (
        left["command_run_id"], "running", 1)


def test_run_ended_on_a_card_that_is_not_open_in_a_graph_run_changes_nothing(flow, flow_id, card):
    engine.run_started(flow_id, card, flow["project_id"])
    engine.run_ended(flow_id, card, flow["project_id"], repository.SUCCEEDED)
    engine.run_ended(flow_id, card, flow["project_id"], repository.FAILED)

    assert service.summary(flow_id, card)["last_run"] is None


def test_parse_commands_fills_the_defaults():
    items, errors = service.parse_commands([{"command": " python ok.py "}])

    assert errors == []
    assert items == [{"command": "python ok.py", "cwd": ".", "timeout_seconds": 300, "on_failure": "stop"}]


def test_parse_commands_returns_no_items_when_any_item_is_bad():
    items, errors = service.parse_commands([{"command": "python ok.py"}, {"command": ""}])

    assert items == []
    assert errors == [{"field": "commands[1].command", "reason": "invalid_command"}]
