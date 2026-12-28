"""``GET /runs/{run_id}/command-result`` once failed cards of the command are discarded: the whole answer, compared with
``expected_command_results/<case>.json``."""
from testkit import command_result_view as view
from testkit.fakes.flow_graph_command_result import command_clock  # noqa: F401  (fixture)
from testkit.seed import flow_graph
from testkit.seed import flow_graph_command_result as results


def discard(client, flow, key):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{key}/discard")
    assert response.status_code == 200 and response.json()["changed"] is True, response.json()


def test_failed_cards_discarded_one_after_the_other(client, flow, admin_user, ai_starts, command_clock):  # noqa: F811
    line = results.failed_cards(flow, admin_user, ai_starts)
    run_id, names = line["run_id"], {"<ai>": line["provider"]["id"]}

    discard(client, flow, line["keys"]["a"])
    view.expect("discarded_and_failed_cards", view.read(client, run_id), names)
    discard(client, flow, line["keys"]["b"])

    view.expect("only_discarded_card_failed", view.read(client, run_id), names)


def test_older_command_whose_failed_card_was_discarded_later(client, flow, admin_user, ai_starts,
                                                             command_clock):  # noqa: F811
    line = results.working_line(flow, admin_user)
    ai_starts.fail_next()
    run_id = flow_graph.start(flow, admin_user, mode="full")["run_id"]
    first = view.read(client, run_id)["command_result"]
    assert first["state"] == "failed"

    flow_graph.start(flow, admin_user, mode="full")
    discard(client, flow, line["keys"]["a"])

    view.expect("older_command_discarded_card", view.read(client, run_id, first["command_seq"]),
                {"<ai>": line["provider"]["id"]})
