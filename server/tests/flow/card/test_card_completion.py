"""Card completion (``flowgate.flow.card.completion``) of a person card in a run: the completion record is the only
source of done. A person approves the card's report on the decision route; the card is done once with one record, the
next card opens once, a resent decision changes nothing, an approval made before the start completes at the first
command, a report changed after its approval loses that approval (a card with no review then completes the changed
revision as submitted), and a Time Machine rewind revokes the record."""
import pytest

from flowgate.flow.card.completion import completion
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_card, flow_graph


def card(keys, alias):
    return {"node_key": keys[alias], "node_type": "custom", "doc_type": None}


def write_card(client, flow, node, report):
    """The card's instruction and report bodies (a decision judges both); returns the stored report."""
    flow_card.write_line(client, flow, node, "instruction", "Write the login page.\n")
    return flow_card.write_line(client, flow, node, "report", report)


def approve_report(client, flow, node, key="approve-report"):
    request = flow_card.decision_request(client, flow, node, "report", key=key)
    response = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{node['node_key']}/documents/report/decision",
                           json=request)
    assert response.status_code == 200, response.text
    return request, response.json()


def opened(run_id, node_key):
    return [new for key, _old, new, _cause in flow_graph.run_events(run_id) if key == node_key and new == "open"]


@pytest.fixture
def line(card_flow, admin_user):
    """``r -> a -> b`` of person cards (no AI roles), confirmed and not started. Returns the node keys."""
    return flow_graph.linear(card_flow, admin_user, 2)["keys"]


def test_approved_report_completes_the_card_once_and_opens_the_next(client, card_flow, admin_user, line):
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]
    a = card(line, "a")
    report = write_card(client, card_flow, a, "The login page is done.\n")

    approve_report(client, card_flow, a)

    states = flow_graph.node_states(run_id)
    assert (states[line["a"]], states[line["b"]]) == ("done", "open")
    records = completion.node_completions(run_id, line["a"])
    assert [(r["status"], r["cause"], r["actor_kind"], r["actor_id"], r["result_doc_id"]) for r in records] == [
        ("applied", "human_approved", "user", admin_user["user_id"], report["doc_id"])]
    assert records[0]["requested_by"] == admin_user["user_id"] and records[0]["verdict_id"] is None
    done = [cause for key, _old, new, cause in flow_graph.run_events(run_id) if key == line["a"] and new == "done"]
    assert len(done) == 1


def test_resent_decision_and_repeated_completion_keep_the_one_record(client, card_flow, admin_user, line):
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]
    a = card(line, "a")
    report = write_card(client, card_flow, a, "The login page is done.\n")
    request, _first = approve_report(client, card_flow, a)
    first = completion.node_completions(run_id, line["a"])

    again = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{line['a']}/documents/report/decision",
                        json=request)
    repeated = completion.complete(card_flow["group_id"], report["doc_id"], cause=completion.HUMAN_SUBMITTED)

    assert again.status_code == 200 and again.json()["replayed"] is True
    assert (repeated["completion_id"], repeated["status"], repeated["created"]) == (
        first[0]["completion_id"], "applied", False)
    assert completion.node_completions(run_id, line["a"]) == first
    assert len(opened(run_id, line["b"])) == 1


def test_report_approved_before_the_start_completes_at_the_first_command(client, card_flow, admin_user, line):
    a = card(line, "a")
    write_card(client, card_flow, a, "Done before the run.\n")
    approve_report(client, card_flow, a)

    run_id = flow_graph.start(card_flow, admin_user)["run_id"]

    assert flow_graph.node_states(run_id)[line["a"]] == "done"
    assert [r["status"] for r in completion.node_completions(run_id, line["a"])] == ["applied"]


def test_report_changed_after_its_approval_completes_as_submitted_not_as_approved(client, card_flow, admin_user,
                                                                                 line):
    a = card(line, "a")
    approved = write_card(client, card_flow, a, "First body.\n")
    approve_report(client, card_flow, a)
    changed = client.post(f"/api/v2/flows/{card_flow['group_id']}/nodes/{line['a']}/slots/report/document/revisions",
                          json={"expected_doc_id": approved["doc_id"], "expected_revision": approved["revision_no"],
                                "content": "Changed after the approval.\n", "idempotency_key": "change-report"})
    assert changed.status_code == 200, changed.text

    run_id = flow_graph.start(card_flow, admin_user)["run_id"]

    records = [(r["status"], r["cause"], r["result_doc_id"], r["revision_no"])
               for r in completion.node_completions(run_id, line["a"])]
    assert flow_graph.node_states(run_id)[line["a"]] == "done"
    assert records == [("applied", "human_submitted", approved["doc_id"], approved["revision_no"] + 1)]


def test_rewind_revokes_the_completion_and_takes_the_cards_back(client, card_flow, admin_user, line):
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]
    a = card(line, "a")
    write_card(client, card_flow, a, "The login page is done.\n")
    approve_report(client, card_flow, a)

    response = client.post(f"/api/v1/runs/{run_id}/nodes/{line['a']}/time-machine")

    assert response.status_code == 200, response.text
    records = completion.node_completions(run_id, line["a"])
    assert [(r["status"], r["status_reason"]) for r in records] == [("revoked", "time_machine")]
    states = flow_graph.node_states(run_id)
    assert (states[line["a"]], states[line["b"]]) == ("pending", "pending")


def test_result_no_card_reviews_is_refused(client, card_flow, admin_user, line):
    flow_graph.start(card_flow, admin_user)
    report = write_card(client, card_flow, card(line, "a"), "Not approved yet.\n")

    with pytest.raises(completion.CompletionRefused) as refused:
        completion.complete(card_flow["group_id"], report["doc_id"], cause=completion.HUMAN_SUBMITTED)

    assert refused.value.code == "node_not_in_review"


@pytest.mark.parametrize("cause, actor_kind, code", [
    ("guessed", "user", "unknown_cause"),
    (completion.HUMAN_SUBMITTED, "robot", "unknown_actor_kind"),
])
def test_record_with_an_unknown_cause_or_actor_is_refused(card_flow, admin_user, line, cause, actor_kind, code):
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]

    with pytest.raises(completion.CompletionRefused) as refused:
        completion.record(card_flow["group_id"], run_id, line["a"], None, "doc_none", cause=cause,
                          actor_kind=actor_kind, actor_id=admin_user["user_id"], requested_by=None)

    assert refused.value.code == code
    assert completion.node_completions(run_id, line["a"]) == []
