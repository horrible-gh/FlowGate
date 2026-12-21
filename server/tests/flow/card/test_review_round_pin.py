"""The review round a scenario anchor's approval and its review registration are pinned to: the round of the verdict
row itself, never the scenario as it is read again later.

* a pass approves only the round of its pass row: a scenario change between the pass and the approval is refused;
* a spent review count approves only the round of the loop's last verdict: a change after that verdict, before the
  decision is stored, is refused;
* a review receipt is bound to the round it was issued in: a scenario change before the real submission refuses it,
  a new receipt registers the new round, one round registers one verdict, and a change landing inside the
  registration rolls the registration back."""
from types import SimpleNamespace

import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import test_cycle
from flowgate.flow.card.settings.review import assigned, exhaustion
from flowgate.flow.card.settings.runtime import run_reads
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.repository import document_review_rounds as review_rounds
from flowgate.workspace.document.repository import document_reviews, documents
from testkit.fakes.card_cycle import (
    CardWorld, no_stored_card_values, review_assignment, review_run, scenario_changed_at_review_write)
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.seed import flow_card

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
RUN_ID = "aiv2_20261221_904001"
TS = {"doc_id": "ts", "type_code": "TS", "revision_no": 1, "rejection_count": 2, "doc_review_status": "rejected"}


def _stopped(monkeypatch, stop_reason):
    """The result review of the test card ``k`` and its loop, stopped on ``stop_reason``."""
    review = review_assignment(monkeypatch, "TS", review_count=2)
    no_stored_card_values(monkeypatch)
    loop = {**assigned.review_loop_request("flow", review), "test_card_cycle": True, "current_stage": "stopped",
            "stop_reason": stop_reason}
    return {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}, loop


@pytest.mark.parametrize("changed, rounds", [
    pytest.param(0, [5], id="the round of the pass: approved"),
    pytest.param(1, [], id="the scenario changed after the pass was read: not approved"),
])
def test_a_pass_approves_only_the_round_of_its_pass_row(monkeypatch, changed, rounds):
    a, loop = _stopped(monkeypatch, assigned.PASSED_STOP)
    world = CardWorld(monkeypatch, a, TS, change_seq=4)
    world.passed = 5                                       # the pass row: revision 1 + scenario change 4
    world.between = lambda: world.scenario.update(change_seq=4 + changed)

    assigned.consume_loop_verdict("flow", a, loop, assigned.AUTO, [])

    assert world.rows[world.key]["verdict"] == sa.PASSED
    assert world.rounds == rounds                          # never the round read again after the pass
    assert world.approved == ([("ts", 1, assigned.auto_approval.AUTOMATION, "k")] if rounds else [])


@pytest.mark.parametrize("changed, rounds", [
    pytest.param(0, [5], id="no change since the last issues: approved"),
    pytest.param(1, [], id="changed after the last issues, before the decision was stored: not approved"),
])
def test_a_spent_count_approves_only_the_round_of_the_loops_last_verdict(monkeypatch, changed, rounds):
    a, loop = _stopped(monkeypatch, exhaustion.EXHAUSTED)
    world = CardWorld(monkeypatch, a, TS, stored={"after_review_exhausted": "continue"}, change_seq=4)
    world.scenario["change_seq"] += changed                # the last issues were registered in round 5

    assigned.consume_loop_verdict("flow", a, loop, assigned.AUTO, [])

    decided = [data for cause, data in world.events if cause == exhaustion.DECIDED]
    assert [(d["revision_no"], d["round_revision_no"]) for d in decided] == [(1, 5)]
    assert world.rows[world.key]["verdict"] == sa.AUTO_APPROVED
    assert world.rounds == rounds


@pytest.fixture
def scenario(card_flow, admin_user):
    card = flow_card.test_card(card_flow, admin_user)
    node = service.card_node(card_flow["group_id"], card["node_key"])
    ctx = SimpleNamespace(flow_id=card_flow["group_id"])
    with_flow_guard(card_flow["group_id"], lambda: test_cycle.secure_scenario(ctx, node, admin_user["user_id"]))
    return scenario_store.get_scenario_for_card(card_flow["group_id"], card["node_key"])


@pytest.fixture
def anchor(scenario):
    return documents.get_by_id(scenario["anchor_doc_id"])


@pytest.fixture
def judged(scenario, admin_user):
    """Every case of the scenario judged, so a pass verdict may stand; the required case."""
    actor = {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}
    required, optional = service.register_cases(scenario, [
        {"case_label": "TC-001", "title": "required", **MANUAL},
        {"case_label": "TC-002", "title": "optional", "required": False, **MANUAL}], by="ai")
    run, = service.start_runs(scenario, [required["case_id"]], actor)
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor)
    for case, verdict, exec_id in ((required, "pass", run["exec_id"]), (optional, "fail", None)):
        service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": exec_id, "verdict": verdict}],
                               reviewer_kind="ai", reviewer_name="reviewer")
    return required


@pytest.fixture
def reviewer(monkeypatch, anchor, admin_user, api_client):
    """``reviewer()``: a client with a new review token of the live review run for the anchor, and its pass verdict."""
    token = review_run(monkeypatch, anchor, RUN_ID)
    payload = {"action": "review", "project": anchor["project_id"], "doc_id": anchor["doc_id"], "verdict": "pass",
               "findings": [], "comment": "every case judged"}
    return lambda: (api_client(token=token(admin_user["user_id"])), payload)


def _dry_run(client, payload):
    response = client.post("/api/v1/inbox", json=dict(payload, dry_run=True))
    assert response.status_code == 200, response.text
    return response.json()["receipt"]


def _submit(client, payload, receipt):
    return client.post("/api/v1/inbox", json=dict(payload, receipt=receipt))


def _round(anchor):
    return review_rounds.round_revision(documents.get_by_id(anchor["doc_id"]))


def _registered(anchor):
    """The rounds of the anchor's review rows, newest first."""
    return [int(row["revision_no"]) for row in document_reviews.list_by_doc(anchor["doc_id"])]


def test_the_decided_round_is_the_round_of_the_runs_last_verdict(scenario, anchor, admin_user):
    first = _round(anchor)
    document_reviews.insert_review(anchor["doc_id"], first, admin_user["user_id"], "issues", "[]", None, now_iso(),
                                   review_run_id="loop-1")
    scenario_store.bump_change_seq(scenario["scenario_id"])           # changed after the last issues

    assert _round(anchor) == first + 1
    assert review_rounds.decided_round(documents.get_by_id(anchor["doc_id"]), "loop-1") == first
    assert review_rounds.decided_round(anchor, "another-run") is None   # no verdict of that run: nothing to pin
    assert review_rounds.decided_round({**anchor, "type_code": "TR"}, None) == int(anchor["revision_no"] or 0)


def test_the_passed_round_is_the_round_of_the_pass_row(scenario, anchor, admin_user):
    first = _round(anchor)
    document_reviews.insert_review(anchor["doc_id"], first, admin_user["user_id"], "pass", "[]", None, now_iso(),
                                   review_run_id="loop-1")

    assert run_reads.passed_round(anchor["doc_id"]) == first
    scenario_store.bump_change_seq(scenario["scenario_id"])
    assert run_reads.passed_round(anchor["doc_id"]) is None


def test_a_receipt_issued_before_a_scenario_change_is_refused_and_a_new_one_registers_the_new_round(
        judged, anchor, reviewer):
    client, payload = reviewer()
    issued = _round(anchor)
    stale = _dry_run(client, payload)
    service.update_case(judged, {"title": "renamed"}, by="ai")       # a display change: the case verdicts stand
    refused = _submit(client, payload, stale)

    assert _round(anchor) == issued + 1
    assert (refused.status_code, refused.json()["reason"]) == (409, "receipt_stale_revision")
    assert _registered(anchor) == []
    stored = _submit(client, payload, _dry_run(client, payload))
    assert stored.status_code == 201, stored.text
    assert _registered(anchor) == [issued + 1]


def test_one_round_registers_one_verdict_and_a_changed_scenario_takes_a_new_receipt(judged, anchor, reviewer):
    first, payload = reviewer()
    registered = _round(anchor)
    assert _submit(first, payload, _dry_run(first, payload)).status_code == 201
    retry, _ = reviewer()                                             # the run's next token, the same round
    duplicate = _submit(retry, payload, _dry_run(retry, payload))

    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "review_round_already_registered")
    service.update_case(judged, {"title": "renamed"}, by="ai")
    stored = _submit(retry, payload, _dry_run(retry, payload))
    assert stored.status_code == 201, stored.text
    assert _registered(anchor) == [registered + 1, registered]


def test_case_verdicts_written_again_after_the_registration_keep_the_round(judged, scenario, anchor, reviewer):
    first, payload = reviewer()
    assert _submit(first, payload, _dry_run(first, payload)).status_code == 201
    seq = scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]
    registered = _round(anchor)
    service.record_reviews(scenario, [{"case_id": judged["case_id"], "exec_id": service.latest_run(judged)["exec_id"],
                                       "verdict": "pass"}], reviewer_kind="ai", reviewer_name="reviewer")

    assert scenario_store.get_scenario(scenario["scenario_id"])["change_seq"] == seq
    assert _round(anchor) == registered
    retry, _ = reviewer()                                             # the same run retried in the same stage
    duplicate = _submit(retry, payload, _dry_run(retry, payload))
    assert (duplicate.status_code, duplicate.json()["code"]) == (409, "review_round_already_registered")
    assert _registered(anchor) == [registered]


def test_a_scenario_change_inside_the_registration_rolls_it_back(monkeypatch, judged, scenario, anchor, reviewer):
    client, payload = reviewer()
    receipt = _dry_run(client, payload)
    restore = scenario_changed_at_review_write(monkeypatch, scenario["scenario_id"])

    refused = _submit(client, payload, receipt)

    assert (refused.status_code, refused.json()["reason"]) == (409, "receipt_stale_revision")
    assert _registered(anchor) == []
    restore()
    stored = _submit(client, payload, receipt)        # nothing the refused registration wrote survived
    assert stored.status_code == 201, stored.text
    assert _registered(anchor) == [_round(anchor)]
