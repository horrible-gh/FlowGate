"""``GET /runs/{run_id}/command-result`` of a command that waits for a person: the order of its messages, why its cards
wait, what blocks it and the attachments to decide, the whole answer compared with
``expected_command_results/<case>.json``."""
import pytest

from flowgate.flow.card.settings.runtime import auto_approval
from flowgate.flow.graph.store import run_store
from testkit import command_result_view as view
from testkit.fakes.flow_graph import run_clock_stands_still  # noqa: F401  (fixture)
from testkit.fakes.flow_graph_command_result import command_clock  # noqa: F401  (fixture)
from testkit.seed import flow_card_review
from testkit.seed import flow_graph_command_result as results

STAGE = "result_review"


@pytest.fixture
def waiting(flow, admin_user, command_clock):  # noqa: F811
    """``(run_id, key)``: a run that waits for a person to do card ``a`` (``key``)."""
    line = results.waiting(flow, admin_user)
    return line["run_id"], line["keys"]["a"]


@pytest.fixture
def reviewed(flow, admin_user, waiting):
    """``(run, doc_id)``: the result of card ``a`` waits in review with nothing recorded about it."""
    run_id, key = waiting
    run = {"run_id": run_id, "node_key": key, "attempt_id": run_store.active_attempt_id(run_id, key)}
    doc_id = flow_card_review.reviewed_document(flow, admin_user, run, STAGE)
    flow_card_review.judged_by_node(run, STAGE, doc_id)
    return run, doc_id


def test_messages_of_one_moment_keep_the_order_they_were_collected_in(client, flow, admin_user,
                                                                      run_clock_stands_still):  # noqa: F811
    line = results.waiting(flow, admin_user)
    run_id, key = line["run_id"], line["keys"]["a"]
    results.command_record(run_id, key, "same-moment")
    assert run_store.set_dispatch(run_id, key, {"token_issued": True, "error_code": "token_issue_failed"}) == 1

    body = view.read(client, run_id)

    assert len({message["at"] for message in body["command_result"]["messages"]}) == 1
    view.expect("messages_of_one_moment", body)


def test_review_verdict_hold(client, flow, waiting):
    run_id, key = waiting

    auto_approval.record_approval_wait(flow["group_id"], key, "doc-expected", "review_not_passed:review_verdict_hold")

    view.expect("review_hold", view.read(client, run_id))


@pytest.mark.parametrize("case, actor", [("waits_for_a_writer", "person"), ("waits_for_ai_setup", "wait_setup")])
def test_card_whose_stage_waits_for_a_person(client, waiting, case, actor):
    run_id, key = waiting

    results.run_event(run_id, "stage_assigned", actor, node_key=key, stage="result", seq=0, actor=actor)

    view.expect(case, view.read(client, run_id))


@pytest.mark.parametrize("case, reason", [
    ("blocking_next_command", None),
    ("blocking_memo", "review_not_passed:review_stalled"),
    ("blocking_issuer", "issuer_lacks_approve"),
    ("blocking_system_error", "approval_refused"),
])
def test_card_in_review_that_blocks_the_run(client, flow, reviewed, case, reason):
    run, doc_id = reviewed
    if reason:
        auto_approval.record_approval_wait(flow["group_id"], run["node_key"], doc_id, reason)

    view.expect(case, view.read(client, run["run_id"]))


def test_card_in_review_that_waits_for_the_writer_to_submit_again(client, flow, reviewed):
    run, doc_id = reviewed
    flow_card_review.spent_review(flow, run, STAGE, doc_id, author="person")

    view.expect("blocking_new_submission", view.read(client, run["run_id"]))


def test_attachments_that_wait_for_a_decision(client, flow, waiting):
    run_id, key = waiting

    results.attachment_request(flow, run_id, key)
    results.attachment_request(flow, "another-run", key, number=2)

    view.expect("attachment_requests", view.read(client, run_id))
