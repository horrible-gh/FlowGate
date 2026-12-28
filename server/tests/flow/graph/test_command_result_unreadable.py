"""``GET /runs/{run_id}/command-result`` while one of its side reads fails: the answer goes on without it, compared
whole with ``expected_command_results/<case>.json``, and the log keeps the name of its logger."""
import logging

import pytest

from flowgate.flow.card.settings.runtime import auto_approval
from flowgate.flow.graph.store import run_store
from testkit import command_result_view as view
from testkit.fakes.flow_graph_command_result import command_clock, unreadable  # noqa: F401  (fixtures)
from testkit.seed import flow_card_review, providers
from testkit.seed import flow_graph_command_result as results

LOGGER = "flowgate.flow.graph.run.command_result"


@pytest.fixture
def read_without(client, caplog, unreadable):  # noqa: F811
    """``read_without(name, run_id)``: the body answered while the read ``name`` fails, and the warnings it logged."""
    def read(name, run_id):
        caplog.clear()
        with caplog.at_level(logging.WARNING), unreadable(name):
            body = view.read(client, run_id)
        return body, [record.getMessage().split(" ")[:3] for record in caplog.records if record.name == LOGGER]

    return read


@pytest.fixture
def waiting(flow, admin_user, command_clock):  # noqa: F811
    """``(run_id, key)``: a run that waits for a person to do card ``a`` (``key``)."""
    line = results.waiting(flow, admin_user)
    return line["run_id"], line["keys"]["a"]


def test_card_in_review_with_an_unreadable_side_read(read_without, flow, admin_user, waiting):
    run_id, key = waiting
    run = {"run_id": run_id, "node_key": key}
    doc_id = flow_card_review.reviewed_document(flow, admin_user, run, "result_review")
    flow_card_review.judged_by_node(run, "result_review", doc_id)
    auto_approval.record_approval_wait(flow["group_id"], key, doc_id, "review_not_passed:review_stalled")
    every_card = 3

    for name, warnings in (("intervention", [["command", "result", "intervention"]] * every_card),
                           ("release", [["command", "result", "release"]]), ("attachments", [])):
        body, logged = read_without(name, run_id)

        assert logged == warnings, name
        view.expect(f"unreadable_{name}", body)


def test_refused_ai_whose_row_is_unreadable(read_without, waiting):
    run_id, key = waiting
    provider = providers.register_provider(name=results.AI_NAME)
    results.run_event(run_id, "stage_assigned", "wait_unavailable", node_key=key, stage="result", seq=0,
                      actor="wait_unavailable", cause_code="inactive", provider_id=provider["id"],
                      provider_name=provider["name"])

    body, logged = read_without("refused_ai", run_id)

    assert logged == [["command", "result:", "refused"]]
    view.expect("unreadable_refused_ai", body, {"<ai>": provider["id"]})


def test_failed_responder_whose_question_is_unreadable_counts(read_without, flow, admin_user,
                                                              command_clock):  # noqa: F811
    line = results.working(flow, admin_user)
    item_id = results.handed_question(line["document"], admin_user, "aiv_responder")
    results.command_record(line["run_id"], line["keys"]["a"], "responder", "call_failed", origin_kind="card_qa",
                           inv_role="qa_response", purpose="qa_response", qa_item_id=str(item_id),
                           qa_card_class="qa_legacy")

    body, logged = read_without("question", line["run_id"])

    assert logged == [["command", "result", "question"]]
    view.expect("unreadable_question", body, {"<ai>": line["provider"]["id"]})


def test_open_card_whose_failure_is_unreadable_is_not_told_failed(read_without, waiting):
    run_id, key = waiting
    assert run_store.set_dispatch(run_id, key, {"token_issued": True, "error_code": "token_issue_failed"}) == 1

    body, logged = read_without("card_failure", run_id)

    assert logged == []
    view.expect("unreadable_card_failure", body)
