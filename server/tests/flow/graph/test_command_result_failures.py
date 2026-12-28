"""``GET /runs/{run_id}/command-result``: the whole answer for each way a card of the command can fail, compared with
``expected_command_results/<case>.json``."""
import pytest

from flowgate.flow.card.settings.runtime import auto_approval
from flowgate.flow.graph.engine.nodes import dispatch
from flowgate.flow.graph.store import run_store
from testkit import command_result_view as view
from testkit.fakes.flow_graph_command_result import command_clock  # noqa: F401  (fixture)
from testkit.seed import flow_graph, providers
from testkit.seed import flow_graph_command_result as results


@pytest.fixture
def waiting(flow, admin_user, command_clock):  # noqa: F811
    """``(run_id, key)``: a run that waits for a person to do card ``a`` (``key``)."""
    line = results.waiting(flow, admin_user)
    return line["run_id"], line["keys"]["a"]


@pytest.fixture
def working(flow, admin_user, command_clock):  # noqa: F811
    """``(run_id, key, names)``: a run whose AI works on card ``a`` (``key``)."""
    line = results.working(flow, admin_user)
    return line["run_id"], line["keys"]["a"], {"<ai>": line["provider"]["id"]}


@pytest.mark.parametrize("case, failures", [("card_failed", 2), ("stage_failed", 1)],
                         ids=["every card failed", "the other card still works"])
def test_card_whose_ai_could_not_be_started(client, flow, admin_user, ai_starts, command_clock,  # noqa: F811
                                            case, failures):
    line = results.failed_cards(flow, admin_user, ai_starts, failures)

    view.expect(case, view.read(client, line["run_id"]), {"<ai>": line["provider"]["id"]})


def test_rejected_card(client, waiting):
    run_id, key = waiting

    results.rejected(run_id, key, "Not right")

    view.expect("rejected", view.read(client, run_id))


def test_card_whose_ai_cannot_be_used(client, waiting):
    run_id, key = waiting
    provider = providers.register_provider(name=results.AI_NAME)

    results.run_event(run_id, "stage_assigned", "wait_unavailable", node_key=key,
                      attempt_id=run_store.active_attempt_id(run_id, key), stage="result", seq=0,
                      actor="wait_unavailable", cause_code="inactive", provider_id=provider["id"],
                      provider_name=provider["name"])

    view.expect("ai_unavailable", view.read(client, run_id), {"<ai>": provider["id"]})


def test_result_the_server_could_not_approve(client, flow, waiting):
    run_id, key = waiting

    auto_approval.record_approval_wait(flow["group_id"], key, "doc-expected", "review_not_passed:retry_exhausted")

    view.expect("auto_approval_failed", view.read(client, run_id))


def test_launch_record_that_failed_to_start(client, working):
    run_id, key, names = working

    results.command_record(run_id, key, "failed-start", "start_failed", result_detail="launch_failed")

    view.expect("start_failed", view.read(client, run_id), names)


def test_card_whose_work_could_not_be_handed_out(client, flow, working):
    run_id, key, names = working
    flow_graph.end_execution(flow_graph.running_execution(run_id, key))

    dispatch.instruction_stage_failed(flow["group_id"], run_id, key)

    view.expect("dispatch_failed", view.read(client, run_id), names)


def test_open_card_that_failed_without_an_event(client, waiting):
    run_id, key = waiting

    assert run_store.set_dispatch(run_id, key, {"token_issued": True, "error_code": "token_issue_failed"}) == 1

    view.expect("node_failed", view.read(client, run_id))


def test_first_failure_takes_the_cause_another_failure_of_its_card_tells(client, waiting):
    run_id, key = waiting
    provider = providers.register_provider(name=results.AI_NAME)
    refused = {"reason": "owner_no_project_access", "requested_provider_id": provider["id"]}

    results.run_event(run_id, "stage_failed", "start_failed", node_key=key, stage="result",
                      fail_cause="start_failed")
    results.run_event(run_id, "stage_failed", "start_failed", node_key=key, stage="result",
                      fail_cause="start_failed", fail_detail=refused)

    view.expect("borrowed_cause", view.read(client, run_id), {"<ai>": provider["id"]})
