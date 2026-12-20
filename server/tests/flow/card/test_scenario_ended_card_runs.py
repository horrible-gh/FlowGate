"""Test card scenario service: the runs of a card that ended keep their results and reviews whatever source the
Group or the card's attempt holds and whether it can be reached; whether the card ended is read from its records --
the card attempt a run was made in, or the scenario's card for a run made in no attempt."""
import pytest

from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixtures
from testkit.seed import flow_card, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS = {"state": "done", "outcome": "pass"}
KEPT = ("done", None, "pass", "valid")


@pytest.fixture
def scenario(card_flow, admin_user):
    card = flow_card.test_card(card_flow, admin_user)
    row, made = service.ensure_scenario(card_flow["group_id"], card["node_key"], by=admin_user["user_id"])
    assert made
    return row


def _register(scenario, checker="ai"):
    case, = service.register_cases(scenario, [{"case_label": "TC-001", "title": "TC-001", **MANUAL,
                                               "checker": checker}], by="ai")
    return case


def _review(scenario, case, run, note=None):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run["exec_id"], "verdict": "pass",
                                       "note": note}], reviewer_kind="ai", reviewer_name="reviewer")


def _state(scenario, case, *, measure):
    state = service.case_states(scenario, [case], measure=measure)[case["case_id"]]
    return state["run_state"], state["rerun_reason"], state["review_result"], state["basis_state"]


def _definition_changed(scenario, case):
    changed = service.update_case(case, {"expected": "two lists", "expected_definition_version": 1}, by="ai")
    return _state(scenario, changed, measure=True)[:2]


def test_a_card_attempt_that_ended_keeps_its_runs_when_its_group_repository_cannot_be_found(scenario, admin_user,
                                                                                         scenario_sources):
    """An ended attempt whose Group repository cannot be found (``judged_source`` raises) and a Group worktree that
    cannot be measured: the run and its review are kept, in the window and for a verdict."""
    sources = scenario_sources()
    token = tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                      action_scope="test_run")["token_id"]
    sources.bind(token, "att-1")
    card = {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True,
            "ref": token}
    case = _register(scenario)
    run, = service.start_runs(scenario, [case["case_id"]], card, token={"token_id": token})
    service.record_result(run, PASS, card, token={"token_id": token})
    _review(scenario, case, run)

    sources.end("att-1")
    sources.repository["found"] = False
    sources.fingerprints.update(group=None, commit=None)

    for measure in (False, True):
        assert _state(scenario, case, measure=measure) == KEPT
    _review(scenario, case, run, note="again")              # a verdict on it is still taken
    assert _definition_changed(scenario, case) == (service.RERUN, service.RERUN_DEFINITION)


@pytest.mark.parametrize("checker", ["person", "external"])
def test_a_run_made_in_no_card_attempt_is_kept_once_the_card_ended(scenario, admin_user, scenario_sources, checker):
    """A person's or an external checker's run has no card attempt: whether its card ended is the scenario card's
    record. Before the card ended a Group change is a rerun; once it ended the run and its review are kept whatever
    the Group worktree holds or whether it can be measured; only a changed case definition asks for a new run."""
    sources = scenario_sources()
    actor = {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}
    if checker == "external":
        actor = {"kind": "external", "user_id": admin_user["user_id"], "name": "p", "card": False,
                 "ref": admin_user["user_id"]}
    case = _register(scenario, "ai" if checker == "person" else "external")
    sources.card["status"] = "active"                     # the card runs
    run, = service.start_runs(scenario, [case["case_id"]], actor)
    done = service.record_result(run, PASS, actor)
    assert "execution_token_id" not in done["basis_detail"]["binding"] and not done.get("attempt_id")
    _review(scenario, case, run)

    sources.fingerprints["group"] = "f2"                  # before the card ended: the Group's change is a rerun
    assert _state(scenario, case, measure=True)[:3] == (service.RERUN, service.RERUN_SOURCE, service.REVIEW_WAITING)

    sources.card["status"] = "ended"                      # the card ended
    for group in ("f2", "f3", None):
        sources.fingerprints["group"] = group
        for measure in (False, True):
            assert _state(scenario, case, measure=measure) == KEPT
    _review(scenario, case, run, note="again")
    assert _definition_changed(scenario, case) == (service.RERUN, service.RERUN_DEFINITION)
