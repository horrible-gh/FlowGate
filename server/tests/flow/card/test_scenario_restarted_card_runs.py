"""Test card scenario service: a card stopped and started again keeps the case runs of its invalidated attempt. They are
judged as runs of the attempt that carries the card on. A passed case keeps its pass on a changed source, and only then
may the card AI run it again; a changed case definition sends it back."""
import pytest
from fastapi import HTTPException

from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixtures
from testkit.seed import flow_card, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
KEPT = ("done", None, "pass", "valid")
CHANGED = ("done", None, "pass", "stale")                 # the pass stands on a changed source


@pytest.fixture
def stopped(card_flow, admin_user, scenario_sources):  # noqa: F811
    """``(sources, scenario, case, run)``: a case run and passed in the card attempt ``att-1``, then the card stopped."""
    node = flow_card.test_card(card_flow, admin_user)
    scenario, _made = service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])
    sources = scenario_sources()
    token = tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                      action_scope="test_run")["token_id"]
    sources.bind(token, "att-1")
    sources.card["status"] = "active"
    actor = {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True, "ref": token}
    case, = service.register_cases(scenario, [{"case_label": "TC-001", "title": "TC-001", **MANUAL}], by="ai")
    run, = service.start_runs(scenario, [case["case_id"]], actor, token={"token_id": token})
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor, token={"token_id": token})
    _review(scenario, case, run)
    sources.stop("att-1")
    return sources, scenario, case, run


def _review(scenario, case, run):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")


def _states(scenario, case):
    """The case's state in the window and for a decision."""
    found = [service.case_states(scenario, [case], measure=measure)[case["case_id"]] for measure in (False, True)]
    return [(state["run_state"], state["rerun_reason"], state["review_result"], state["basis_state"])
            for state in found]


def test_a_card_started_again_on_the_same_source_runs_no_passed_case_again(stopped):
    sources, scenario, case, run = stopped
    sources.stop("att-1", "att-2")
    sources.bind("tok-2", "att-2")
    sources.fingerprints["group"] = "f2"                  # the Group alone moved: the card's own tree is what counts

    assert _states(scenario, case) == [KEPT, KEPT]
    assert service.open_cases(scenario) == []
    _review(scenario, case, run)                          # a verdict on the kept run is taken

    sources.end("att-2")                                  # and it stays once the card is done
    sources.fingerprints.update(attempt=None, group=None, commit=None)
    assert _states(scenario, case) == [KEPT, KEPT]


def test_a_card_started_again_on_another_source_keeps_its_pass(stopped):
    sources, scenario, case, run = stopped
    sources.stop("att-1", "att-2")
    sources.bind("tok-2", "att-2")
    sources.fingerprints["attempt"] = "f2"

    assert _states(scenario, case) == [CHANGED, CHANGED]
    assert service.open_cases(scenario) == []
    with pytest.raises(HTTPException) as refused:         # the old run takes no new verdict
        _review(scenario, case, run)
    assert (refused.value.status_code, refused.value.detail["error"]) == (409, service.CASE_RUN_STALE)


@pytest.mark.parametrize("heir", [None, "att-2"])
def test_until_the_card_has_a_new_tree_its_runs_are_judged_on_the_group_worktree(stopped, heir):
    """Stopped and not started again, or started again with its tree not made yet."""
    sources, scenario, case, _run = stopped
    sources.stop("att-1", heir)

    assert _states(scenario, case) == [KEPT, KEPT]
    sources.fingerprints["group"] = "f2"
    assert _states(scenario, case) == [CHANGED, CHANGED]


def test_a_changed_case_definition_is_run_again_after_the_card_started_again(stopped):
    sources, scenario, case, _run = stopped
    sources.stop("att-1", "att-2")
    sources.bind("tok-2", "att-2")

    changed = service.update_case(case, {"expected": "two lists", "expected_definition_version": 1}, by="ai")

    assert [state[:2] for state in _states(scenario, changed)] == [(service.RERUN, service.RERUN_DEFINITION)] * 2


def _restarted(sources, scenario, admin_user):
    """The card AI of the started-again card: ``(actor, token)``."""
    token = tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                      action_scope="test_run")["token_id"]
    sources.stop("att-1", "att-2")
    sources.bind(token, "att-2")
    return ({"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True,
             "ref": token}, {"token_id": token})


def test_the_card_ai_cannot_run_a_judged_case_again_on_the_same_source(stopped, admin_user):
    sources, scenario, case, run = stopped
    actor, token = _restarted(sources, scenario, admin_user)

    with pytest.raises(HTTPException) as refused:
        service.start_runs(scenario, [case["case_id"]], actor, token=token)

    assert (refused.value.status_code, refused.value.detail) == (
        409, {"error": service.CASE_ALREADY_JUDGED, "case_ids": [case["case_id"]]})
    assert [row["exec_id"] for row in service.case_history(case)["runs"]] == [run["exec_id"]]
    assert _states(scenario, case) == [KEPT, KEPT]


def test_a_person_can_still_run_a_judged_case_again(stopped, admin_user):
    sources, scenario, case, run = stopped
    _restarted(sources, scenario, admin_user)
    person = {"kind": "human", "user_id": admin_user["user_id"], "is_admin": True, "name": "person", "card": False,
              "ref": admin_user["user_id"]}

    again, = service.start_runs(scenario, [case["case_id"]], person)

    assert again["exec_id"] != run["exec_id"]


def test_the_card_ai_runs_a_judged_case_again_once_its_source_changed(stopped, admin_user):
    sources, scenario, case, run = stopped
    actor, token = _restarted(sources, scenario, admin_user)
    sources.fingerprints["attempt"] = "f2"

    again, = service.start_runs(scenario, [case["case_id"]], actor, token=token)
    service.record_result(again, {"state": "done", "outcome": "pass"}, actor, token=token)

    assert again["exec_id"] != run["exec_id"]
    assert _states(scenario, case) == [("done", None, service.REVIEW_WAITING, "valid")] * 2
    _review(scenario, case, again)
    with pytest.raises(HTTPException) as refused:         # judged on this source: not run once more
        service.start_runs(scenario, [case["case_id"]], actor, token=token)
    assert refused.value.detail["error"] == service.CASE_ALREADY_JUDGED
