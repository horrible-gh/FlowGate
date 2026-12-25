"""Test card scenario window: a case that failed and passes after the source besides its tests was fixed is told apart
(``passed_after_fix``); its result stays a pass. Runs made before the product fingerprint was kept are told apart by the
commits they were made on."""
import os

import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import git_timeouts, scenario_repo_sources  # noqa: F401 -- fixtures
from testkit.seed import flow_card

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
BROKEN = {"state": "broken", "broken_reason": "the page did not open"}
CODE, TESTS = "server/app/main.py", "tests/test_a.py"


@pytest.fixture
def scenario(card_flow, admin_user):  # noqa: F811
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
                                       "verdict": verdict}], reviewer_kind="ai", reviewer_name="reviewer")


def _run(scenario, case, actor, result, verdict=None):
    run, = service.start_runs(scenario, [case["case_id"]], actor)
    service.record_result(run, result, actor)
    if verdict:
        _review(scenario, case, run, verdict)


def _change(root, *paths):
    for path in paths:
        with (root / path).open("a", encoding="utf-8") as file:
            file.write("# changed\n")


def _commit(sources, *paths):
    """The commit of ``sources.group`` after ``paths`` changed."""
    _change(sources.group, *paths)
    sources.git(sources.group, "commit", "-q", "-a", "-m", "change")
    return sources.git(sources.group, "rev-parse", "HEAD")


def _look(scenario):
    """The first case's result as the window reads it, and whether it passed after a fix."""
    current = service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))["cases"][0]["current"]
    return current["review_result"], current["passed_after_fix"]


@pytest.mark.parametrize("result, verdict, changed, redefined, fixed", [
    pytest.param(PASS, "fail", [CODE], False, True, id="review fail, code fixed"),
    pytest.param(FAIL, None, [CODE], False, True, id="run fail, code fixed"),
    pytest.param(PASS, "fail", [CODE, TESTS], False, True, id="code and tests fixed"),
    pytest.param(PASS, "fail", [CODE], True, True, id="code and definition fixed"),
    pytest.param(PASS, "fail", [], True, False, id="only the definition fixed"),
    pytest.param(PASS, "fail", [TESTS], False, False, id="only a test file fixed"),
    pytest.param(FAIL, "fail", [], False, False, id="run again unchanged"),
    pytest.param(BROKEN, None, [], False, False, id="broken, then run again"),
    pytest.param(BROKEN, None, [CODE], False, False, id="broken, code changed"),
    pytest.param(PASS, "pass", [CODE], False, False, id="passed before the change too"),
])
def test_a_pass_is_after_a_fix_only_when_the_code_changed_since_a_fail(
        scenario, case, person, scenario_repo_sources, result, verdict, changed, redefined, fixed):  # noqa: F811
    root = scenario_repo_sources().group
    _run(scenario, case, person, result, verdict)
    _change(root, *changed)
    if redefined:
        case = service.update_case(case, {"expected": "two lists", "expected_definition_version": 1}, by="ai")

    _run(scenario, case, person, PASS, "pass")

    assert _look(scenario) == ("pass", fixed)


def test_only_a_pass_that_counts_now_is_after_a_fix(client, scenario, case, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    _run(scenario, case, person, FAIL, "fail")
    assert _look(scenario) == ("fail", False)
    _change(root, CODE)
    assert _look(scenario) == ("fail", False)             # shown as recorded until the case runs again
    _run(scenario, case, person, PASS)
    assert _look(scenario) == ("waiting", False)
    _review(scenario, case, service.latest_run(case), "pass")

    one = client.get(f"/api/v1/test-cases/{case['case_id']}").json()["current"]
    assert (one["review_result"], one["passed_after_fix"]) == _look(scenario) == ("pass", True)


def test_a_fail_given_without_a_run_is_compared_by_the_source_it_was_given_on(
        scenario, case, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    _review(scenario, case, None, "fail")
    _change(root, CODE)
    _run(scenario, case, person, PASS, "pass")

    assert _look(scenario) == ("pass", True)


def _failed_before_fingerprints(case, commit, dirty=False):
    """A failed run as it was kept before the product fingerprint: its commit only."""
    run, _made = scenario_store.insert_run(case["case_id"], definition_version=1, actor_kind="human")
    scenario_store.finish_run(run["exec_id"], state="done", outcome="fail", source_commit=commit, source_dirty=dirty)


@pytest.mark.parametrize("changed, dirty, known, fixed", [
    pytest.param([CODE], False, True, True, id="code"),
    pytest.param([CODE, TESTS], False, True, True, id="code and tests"),
    pytest.param([TESTS], False, True, False, id="tests only"),
    pytest.param([CODE], True, True, False, id="uncommitted work in the failed run"),
    pytest.param([CODE], None, True, False, id="not recorded whether it had uncommitted work"),
    pytest.param([CODE], False, False, False, id="a commit the repository does not hold"),
])
def test_an_older_run_is_compared_by_its_commit(scenario, case, person, scenario_repo_sources, changed, dirty, known,
                                                fixed):  # noqa: F811
    sources = scenario_repo_sources()
    before = sources.git(sources.group, "rev-parse", "HEAD")
    _failed_before_fingerprints(case, before if known else "0" * 40, dirty)
    _commit(sources, *changed)
    _run(scenario, case, person, PASS, "pass")

    assert _look(scenario) == ("pass", fixed)


def test_an_older_run_without_a_commit_leaves_a_plain_pass(scenario, case, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    _failed_before_fingerprints(case, None)
    _change(root, CODE)
    _run(scenario, case, person, PASS, "pass")

    assert _look(scenario) == ("pass", False)


@pytest.mark.parametrize("older", [False, True], ids=["by fingerprint", "by commit"])
@pytest.mark.parametrize("path, fixed", [(CODE, True), (TESTS, False)])
def test_making_a_file_executable_is_told_the_same_by_either_comparison(
        scenario, case, person, scenario_repo_sources, older, path, fixed):  # noqa: F811
    if os.name == "nt":
        pytest.skip("no execute bits on Windows")
    sources = scenario_repo_sources()
    if older:
        _failed_before_fingerprints(case, sources.git(sources.group, "rev-parse", "HEAD"))
    else:
        _run(scenario, case, person, FAIL, "fail")
    (sources.group / path).chmod(0o755)
    sources.git(sources.group, "commit", "-q", "-a", "-m", "executable")
    _run(scenario, case, person, PASS, "pass")

    assert _look(scenario) == ("pass", fixed)


def test_two_commits_are_compared_once(scenario, case, person, scenario_repo_sources, git_timeouts):  # noqa: F811
    sources = scenario_repo_sources()
    _failed_before_fingerprints(case, sources.git(sources.group, "rev-parse", "HEAD"))
    _commit(sources, CODE)
    _run(scenario, case, person, PASS, "pass")
    git_timeouts.clear()

    assert _look(scenario) == ("pass", True) and len(git_timeouts) == 1
    assert _look(scenario) == ("pass", True) and len(git_timeouts) == 1


def test_a_commit_fetched_later_is_compared_then(scenario, case, person, scenario_repo_sources, tmp_path):  # noqa: F811
    sources = scenario_repo_sources()
    other = tmp_path / "other"
    sources.git(tmp_path, "clone", "-q", str(sources.group), str(other))
    _change(other, CODE)
    sources.git(other, "-c", "user.email=test@example.invalid", "-c", "user.name=test", "commit", "-q", "-a", "-m",
                "other")
    _failed_before_fingerprints(case, sources.git(other, "rev-parse", "HEAD"))
    _run(scenario, case, person, PASS, "pass")
    assert _look(scenario) == ("pass", False)

    sources.git(sources.group, "fetch", "-q", str(other))

    assert _look(scenario) == ("pass", True)


def test_a_missing_commit_is_asked_for_once_per_look(scenario, case, person, scenario_repo_sources,
                                                     git_timeouts):  # noqa: F811
    scenario_repo_sources()
    second, = service.register_cases(scenario, [{"case_label": "TC-002", "title": "TC-002", **MANUAL}], by="ai")
    for one in (case, second):
        _failed_before_fingerprints(one, "1" * 40)
        _run(scenario, one, person, PASS, "pass")
    git_timeouts.clear()

    assert _look(scenario) == ("pass", False) and len(git_timeouts) == 1
    assert _look(scenario) == ("pass", False) and len(git_timeouts) == 2


def test_no_commit_is_compared_for_a_case_that_never_failed(scenario, case, person, scenario_repo_sources,
                                                            git_timeouts):  # noqa: F811
    sources = scenario_repo_sources()
    _run(scenario, case, person, PASS, "pass")
    _commit(sources, CODE)
    _run(scenario, case, person, PASS, "pass")
    git_timeouts.clear()

    assert _look(scenario) == ("pass", False) and git_timeouts == []
