"""Test card scenario window: a case tested again in a later test card of the Flow keeps the fail of the earlier card, so
its pass after a code fix is told apart (``passed_after_fix``)."""
import pytest
from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources  # noqa: F401 -- fixture
from testkit.seed import cards

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
CODE, TESTS = "server/app/main.py", "tests/test_a.py"


@pytest.fixture
def scenarios(card_flow, admin_user):  # noqa: F811
    """The scenarios of three test cards of one Flow, in the order they are run."""
    nodes = cards.add_cards(card_flow, admin_user, ["First", "Second", "Third"], node_type="document", doc_type="TS")
    return [service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])[0]
            for node in nodes]


@pytest.fixture
def person(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _case(scenario, label="E-21", title="Sign in again", **fields):
    row, = service.register_cases(scenario, [{"case_label": label, "title": title, **MANUAL, **fields}], by="ai")
    return row


def _run(scenario, case, actor, result, verdict=None):
    run, = service.start_runs(scenario, [case["case_id"]], actor)
    service.record_result(run, result, actor)
    if verdict:
        service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run["exec_id"], "verdict": verdict}],
                               reviewer_kind="ai", reviewer_name="reviewer")


def _change(root, *paths):
    for path in paths:
        with (root / path).open("a", encoding="utf-8") as file:
            file.write("# changed\n")


def _look(scenario):
    current = service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))["cases"][0]["current"]
    return current["review_result"], current["passed_after_fix"]


@pytest.mark.parametrize("again, changed, fixed", [
    pytest.param({}, [CODE], True, id="same label and title, code fixed"),
    pytest.param({}, [TESTS], False, id="only a test file fixed"),
    pytest.param({}, [], False, id="nothing fixed"),
    pytest.param({"title": "Another page"}, [CODE], False, id="same label, another title"),
    pytest.param({"label": "E-22"}, [CODE], False, id="same title, another label"),
])
def test_a_pass_in_a_later_card_is_after_a_fix_of_the_earlier_cards_fail(
        scenarios, person, scenario_repo_sources, again, changed, fixed):  # noqa: F811
    root = scenario_repo_sources().group
    first, second, _third = scenarios
    _run(first, _case(first), person, PASS, "fail")
    _change(root, *changed)

    _run(second, _case(second, **again), person, PASS, "pass")

    assert _look(second) == ("pass", fixed)


def test_a_card_between_that_ended_without_a_verdict_does_not_hide_the_fail(
        scenarios, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    first, second, third = scenarios
    _run(first, _case(first), person, PASS, "fail")
    _change(root, CODE)
    _run(second, _case(second), person, PASS)

    _run(third, _case(third), person, PASS, "pass")

    assert (_look(second), _look(third)) == (("waiting", False), ("pass", True))


def test_a_case_named_as_the_one_it_tests_again_counts_under_any_label_and_title(
        scenarios, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    first, second, third = scenarios
    failed = _case(first)
    _run(first, failed, person, PASS, "fail")
    _change(root, CODE)

    renamed = _case(second, "R-01", "Sign in again after the fix", retest_of=failed["case_id"])
    _run(second, renamed, person, PASS, "pass")
    _run(third, _case(third, "R-01", "Sign in again after the fix"), person, PASS, "pass")

    assert renamed["retest_of"] == failed["case_id"]
    assert _look(second) == _look(third) == ("pass", True)


def test_a_fail_of_a_later_card_leaves_the_earlier_pass_as_it_was(scenarios, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    first, second, _third = scenarios
    _run(first, _case(first), person, PASS, "pass")
    _change(root, CODE)
    _run(second, _case(second), person, FAIL, "fail")

    assert (_look(first), _look(second)) == (("pass", False), ("fail", False))


@pytest.mark.parametrize("named", ["unknown", "own card", "not an id"])
def test_only_a_case_of_another_card_of_the_flow_can_be_named(scenarios, named):
    first = scenarios[0]
    retest_of = {"unknown": "tc_none", "own card": _case(first)["case_id"], "not an id": 7}[named]

    with pytest.raises(HTTPException) as refused:
        _case(first, "E-30", retest_of=retest_of)

    assert refused.value.status_code == 422 and refused.value.detail["field"] == "retest_of"
    assert scenario_store.get_case_by_label(first["scenario_id"], "E-30") is None
