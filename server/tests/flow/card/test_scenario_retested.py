"""Test card scenario window: a case whose verdict now is a fail shows as broken while its recorded run stays as it was
(``left_broken``), and one carried out again after it failed or was broken is told apart (``retested``)."""
import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources  # noqa: F401 -- fixture
from testkit.seed import flow_card

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
BROKEN = {"state": "broken", "broken_reason": "the page did not open"}
SKIPPED = {"state": "skipped", "skip_reason": "no device"}
PLAIN, LEFT_BROKEN, RETESTED = (False, False), (True, False), (False, True)


@pytest.fixture
def scenario(card_flow, admin_user, scenario_repo_sources):  # noqa: F811
    scenario_repo_sources()
    node = flow_card.test_card(card_flow, admin_user)
    row, _made = service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])
    return row


@pytest.fixture
def person(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


@pytest.fixture
def case(scenario):
    row, = service.register_cases(scenario, [{"case_label": "TC-001", "title": "TC-001", **MANUAL}], by="ai")
    return row


def _review(scenario, case, run, verdict):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run and run["exec_id"],
                                       "verdict": verdict}], reviewer_kind="human", reviewer_name="reviewer")


def _run(scenario, case, actor, result, *verdicts):
    run, = service.start_runs(scenario, [case["case_id"]], actor)
    service.record_result(run, result, actor)
    for verdict in verdicts:
        _review(scenario, case, run, verdict)
    return run


def _current(scenario):
    return service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))["cases"][0]["current"]


def _look(scenario):
    current = _current(scenario)
    return current["left_broken"], current["retested"]


def test_a_failed_case_shows_as_broken_until_the_same_run_is_judged_a_pass(client, scenario, case, person):
    run = _run(scenario, case, person, PASS, "fail")

    one = client.get(f"/api/v1/test-cases/{case['case_id']}").json()["current"]
    assert (one["left_broken"], one["retested"]) == _look(scenario) == LEFT_BROKEN
    assert (one["run_state"], one["outcome"], one["review_result"]) == ("done", "pass", "fail")
    assert scenario_store.get_run(run["exec_id"])["state"] == "done"

    _review(scenario, case, run, "pass")

    assert _look(scenario) == PLAIN and _current(scenario)["previously_failed"] is False


@pytest.mark.parametrize("before, verdicts", [
    pytest.param(PASS, ["fail"], id="judged a fail"),
    pytest.param(FAIL, [], id="failed and not judged"),
    pytest.param(BROKEN, [], id="broken"),
])
@pytest.mark.parametrize("again, waiting, passed", [
    pytest.param(PASS, RETESTED, RETESTED, id="run again well"),
    pytest.param(FAIL, LEFT_BROKEN, RETESTED, id="failed again"),
    pytest.param(SKIPPED, PLAIN, PLAIN, id="skipped"),
])
def test_a_case_run_again_after_a_fail_is_told_apart(scenario, case, person, before, verdicts, again, waiting, passed):
    _run(scenario, case, person, before, *verdicts)

    run = _run(scenario, case, person, again)
    assert _look(scenario) == waiting and _current(scenario)["review_result"] == service.REVIEW_WAITING
    _review(scenario, case, run, "pass")
    assert _look(scenario) == passed
    _review(scenario, case, run, "fail")
    assert _look(scenario) == LEFT_BROKEN


def test_a_run_in_flight_is_neither(scenario, case, person):
    _run(scenario, case, person, PASS, "fail")
    service.start_runs(scenario, [case["case_id"]], person)

    assert _look(scenario) == PLAIN and _current(scenario)["previously_failed"] is True


def test_a_fail_given_without_a_run_shows_as_broken_until_the_case_runs(scenario, case, person):
    _review(scenario, case, None, "fail")
    assert _look(scenario) == LEFT_BROKEN
    assert (_current(scenario)["run_state"], _current(scenario)["previously_failed"]) == (service.NOT_RUN, False)

    _run(scenario, case, person, PASS)

    assert _look(scenario) == RETESTED


def test_a_failed_case_stays_broken_while_only_its_definition_changed(scenario, case, person):
    _run(scenario, case, person, PASS, "fail")
    case = service.update_case(case, {"expected": "two lists", "expected_definition_version": 1}, by="ai")
    assert _look(scenario) == LEFT_BROKEN and _current(scenario)["previously_failed"] is False

    _run(scenario, case, person, PASS)

    assert _look(scenario) == RETESTED


@pytest.mark.parametrize("result, verdicts", [
    pytest.param(PASS, ["pass"], id="passed"),
    pytest.param(PASS, [], id="not judged"),
    pytest.param(FAIL, [], id="failed once and not judged"),
])
def test_a_case_that_did_not_fail_before_is_not_retested(scenario, case, person, result, verdicts):
    _run(scenario, case, person, PASS, "pass")
    _run(scenario, case, person, result, *verdicts)

    assert _look(scenario) == PLAIN
