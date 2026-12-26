"""A test card that stopped on its broken cases, started again by a command: its review AI goes first when nothing is
left to run, its execution AI while a case is broken or never ran. A broken case that ran again and succeeded has its
remarks resolved, whoever ran it."""
import json

import pytest

from flowgate.ai.invoke.engine import review
from flowgate.delivery.verify.repository import ts_case_remarks
from flowgate.delivery.verify.repository import ts_runs
from flowgate.flow.card.scenario import executor, service
from flowgate.flow.card.settings import test_cycle
from flowgate.flow.card.settings.review import assigned_entries
from flowgate.flow.card.settings.runtime import run_reads, run_steps
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run.execution import scheduling
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_engine  # noqa: F401 -- fixture
from testkit.fakes.judged_card import card_of, one_case_failed
from testkit.fakes.reviewer import Reviewer
from testkit.seed import judged_review


@pytest.fixture
def stopped(card_flow, admin_user, monkeypatch, api_client):  # noqa: F811
    """``stopped(rounds, left)``: the last card of the line stopped on TC-002, which failed; ``left``: cases that never
    ran, which send the card back or spend its only round."""
    def make(rounds=3, left=()):
        card = card_of(card_flow, admin_user, followed=False)
        one_case_failed(card)
        if left:
            card.register(*left)
        card.in_review(rounds=rounds)
        Reviewer(monkeypatch, api_client, card.user, card.doc_id).ends(verdict="pass", findings=[])
        card.run_ends()
        judged_review.execution_ended(card.review)
        card.assign_ai_roles()
        assert card.wait_reason == "review_not_passed:cases_left_broken"
        return card
    return make


def started_again(card):
    """The next step command asks the card again: ``(kind, the loop)`` of what it requested. Nothing starts here."""
    flow_id, run = card.flow["group_id"], run_reads.active_run(card.flow["group_id"])
    assert with_flow_guard(flow_id, lambda: assigned_entries.rerequest_review_locked(
        run_steps.load_context(run), card.node_run))
    request, = scheduling.requests(card.run["run_id"])
    return request["kind"], json.loads(request["request_json"])["loop"]


# ── who goes first ──

def test_a_card_whose_broken_case_ran_again_starts_with_its_review(stopped):
    card = stopped()
    card.done(card.cases[1])

    kind, loop = started_again(card)

    assert (kind, bool(loop["starts_with_rework"])) == ("review", False)
    assert card.doc["doc_review_status"] == "pending_review"
    # the review AI is left with that case alone: the other one keeps its verdict
    states = service.case_states(card.scenario, card.cases)
    assert [states[case["case_id"]]["review_result"] for case in card.cases] == ["pass", "waiting"]


def test_a_card_sent_back_before_starts_with_its_review_too(stopped):
    card = stopped(rounds=1, left=("TC-003",))
    assert card.doc["doc_review_status"] == "rejected"
    for case in card.cases[1:]:
        card.done(case)

    kind, _loop = started_again(card)

    assert kind == "review" and card.doc["doc_review_status"] == "revised"


def still_broken(card):
    pass


def broken_again(card):
    card.done(card.cases[1], state="broken", broken_reason="the page did not open")


def one_never_run(card):
    card.done(card.cases[1])
    card.register("TC-003")


@pytest.mark.parametrize("change, named", [
    (still_broken, "TC-002"), (broken_again, "TC-002"), (one_never_run, "TC-003")])
def test_a_card_with_a_case_broken_or_never_run_starts_with_the_execution_ai(stopped, change, named):
    card = stopped()
    change(card)

    kind, loop = started_again(card)

    assert (kind, bool(loop["starts_with_rework"])) == ("rework", True)
    told = test_cycle.broken_return(card.doc)                      # what the execution AI is told is left
    assert told.startswith("## Cases left to run") and [
        line.split(":")[0] for line in told.splitlines()[1:]] == ["- " + named]


def test_the_execution_ai_that_only_ran_the_broken_case_hands_the_card_to_the_review(stopped):
    card = stopped()
    assert started_again(card)[0] == "rework"
    assert not test_cycle.reworked_since_rejection(card.doc)

    card.done(card.cases[1])

    assert review.reworked_since_rejection(card.doc_id, after_rework=True)


# ── the remarks of a case that ran again ──

def remarked(card, case, by="human"):
    return service.add_remark(card.scenario, case, {"text": "the list is empty"}, author_kind=by,
                              author_name="reviewer")["remark_id"]


def open_remarks(card):
    return {row["remark_id"] for row in ts_case_remarks.list_by_scenario(card.scenario["scenario_id"])
            if (row.get("state") or "open") != "resolved"}


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


@pytest.mark.parametrize("by", ["ai", "human"])
def test_a_failed_case_that_succeeds_has_its_remarks_resolved(card, by):
    cases = one_case_failed(card)
    kept = remarked(card, cases.first, by)                         # it never failed: the case itself is to be fixed
    remarked(card, cases.second, by)

    card.done(cases.second, state="done", outcome="fail")
    assert len(open_remarks(card)) == 2                            # it failed once more

    card.done(cases.second)
    card.done(cases.first)

    assert open_remarks(card) == {kept}


def test_a_broken_case_that_succeeds_has_its_remarks_resolved(card):
    case, = card.register("TC-001")
    card.done(case, state="broken", broken_reason="the page did not open")
    remarked(card, case)

    card.done(case)

    assert open_remarks(card) == set()


def test_a_code_case_the_server_runs_again_has_its_remarks_resolved(card, scenario_engine):  # noqa: F811
    code, = service.register_cases(card.scenario, [{
        "case_label": "TC-001", "title": "TC-001", "check_method": "code", "run_command": "pytest -q tests/test_a.py",
        "expected": "exit 0"}], by="ai")

    def ran(**result):
        scenario_engine(**result)
        run, = service.start_runs(card.scenario, [code["case_id"]], card.actor)
        executor.execute(ts_runs.get_run(run["engine_job_id"]))

    ran(refusal="no tree to run it in")                            # broken: the engine could not run it
    remarked(card, code)
    assert len(open_remarks(card)) == 1

    ran()

    assert open_remarks(card) == set()
