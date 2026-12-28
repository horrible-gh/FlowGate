"""``GET /runs/{run_id}/command-result``: the whole answer for each state a command can be in, compared with
``expected_command_results/<case>.json``."""
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.store import run_store
from testkit import command_result_view as view
from testkit.fakes.flow_graph_command_result import command_clock  # noqa: F401  (fixture)
from testkit.seed import flow_graph
from testkit.seed import flow_graph_command_result as results
from testkit.seed.flow_graph_work import Work


def test_running_command_then_replaced_by_another_command(client, flow, admin_user, command_clock):  # noqa: F811
    line = results.working(flow, admin_user)
    run_id, names = line["run_id"], {"<ai>": line["provider"]["id"]}
    first = view.read(client, run_id)
    view.expect("running", first, names)

    run_service.pause_run(flow, run_id, None, admin_user["user_id"])
    flow_graph.start(flow, admin_user, mode="step")

    view.expect("superseded", view.read(client, run_id, first["command_result"]["command_seq"]), names)


def test_command_waiting_for_a_person_then_read_by_its_number_after_the_next(client, flow, admin_user,
                                                                             command_clock):  # noqa: F811
    run_id = results.waiting(flow, admin_user)["run_id"]
    first = view.read(client, run_id)
    view.expect("waiting", first)

    flow_graph.start(flow, admin_user)

    view.expect("older_command", view.read(client, run_id, first["command_result"]["command_seq"]))


def test_completed_command(client, flow, admin_user, command_clock):  # noqa: F811
    line = results.waiting(flow, admin_user)
    work = Work(flow, admin_user, line["keys"], line["run_id"])
    work.finish("a")
    work.finish("b")

    view.expect("completed", view.read(client, work.run_id))


def test_stopped_command(client, flow, admin_user, command_clock):  # noqa: F811
    line = results.working(flow, admin_user)

    run_service.stop_run(flow, line["run_id"], None, admin_user["user_id"])

    view.expect("stopped", view.read(client, line["run_id"]), {"<ai>": line["provider"]["id"]})


def test_subflow_start_and_end_cards(client, flow, admin_user, command_clock):  # noqa: F811
    work = Work(flow, admin_user, results.subflow_line(flow, admin_user))
    work.start()
    work.finish("x")
    work.finish("b")

    view.expect("subflow_ended", view.read(client, work.run_id))


def test_run_left_with_a_merge_conflict_and_no_failed_card(client, flow, admin_user, command_clock):  # noqa: F811
    run_id = results.waiting(flow, admin_user)["run_id"]

    assert run_store.set_idle_reason(run_id, "merge_conflict") == 1

    view.expect("run_merge_conflict", view.read(client, run_id))
