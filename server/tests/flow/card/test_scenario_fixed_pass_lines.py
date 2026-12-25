"""Test card scenario window: a pass after a code fix (``passed_after_fix``) when the test cards work on a line of their
own, when the fix is not committed yet, and when the cards ran in another order than they were made in."""
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources  # noqa: F401 -- fixture
from testkit.seed import cards, tokens

ITEM = {"case_label": "TC-001", "title": "Sign in", "check_method": "manual", "checker": "ai",
        "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
CODE, TESTS = "server/app/main.py", "tests/test_a.py"
LINE = "flow_02"
CHANGES = [pytest.param([CODE], True, id="code fixed"), pytest.param([TESTS], False, id="only a test file fixed"),
           pytest.param([], False, id="nothing fixed")]


@pytest.fixture
def scenarios(card_flow, admin_user):  # noqa: F811
    """The scenarios of two test cards of one Flow, in the order they are made."""
    nodes = cards.add_cards(card_flow, admin_user, ["First", "Second"], node_type="document", doc_type="TS")
    return [service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])[0]
            for node in nodes]


@pytest.fixture
def sources(scenario_repo_sources):  # noqa: F811
    return scenario_repo_sources()


@pytest.fixture
def line(sources, scenarios, tmp_path):
    """The worktree of a line that went its own way, with both test cards on it."""
    root = tmp_path / "line"
    sources.git(sources.group, "worktree", "add", "-q", "-b", LINE, str(root), "HEAD")
    _commit(sources, root, CODE)
    sources.card["lines"].update({scenario["node_key"]: LINE for scenario in scenarios})
    return root


@pytest.fixture
def person(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


@pytest.fixture
def in_attempt(sources, admin_user):
    """``in_attempt(scenario, root)``: the actor and the token of a card attempt whose tree is at the commit of
    ``root``."""
    def start(scenario, root):
        token = tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                          action_scope="test_run")["token_id"]
        tree = sources.attempt("att-" + scenario["scenario_id"])
        sources.git(tree, "checkout", "-q", "--detach", sources.git(root, "rev-parse", "HEAD"))
        sources.bind(token, "att-" + scenario["scenario_id"])
        return {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True,
                "ref": token}, {"token_id": token}
    return start


def _case(scenario):
    row, = service.register_cases(scenario, [ITEM], by="ai")
    return row


def _review(scenario, case, run, verdict):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run["exec_id"], "verdict": verdict}],
                           reviewer_kind="ai", reviewer_name="reviewer")


def _run(scenario, case, actor, result, verdict=None, token=None):
    run, = service.start_runs(scenario, [case["case_id"]], actor, token=token)
    service.record_result(run, result, actor, token=token)
    if verdict:
        _review(scenario, case, run, verdict)
    return run


def _change(root, *paths):
    for path in paths:
        with (root / path).open("a", encoding="utf-8") as file:
            file.write("# changed\n")


def _commit(sources, root, *paths):
    _change(root, *paths)
    if paths:
        sources.git(root, "-c", "user.email=test@example.invalid", "-c", "user.name=test", "commit", "-q", "-a", "-m",
                    "change")


def _look(scenario):
    current = service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))["cases"][0]["current"]
    return current["review_result"], current["passed_after_fix"]


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_fail_of_an_ended_card_is_fixed_on_its_line(scenarios, person, sources, line, in_attempt, changed, fixed):
    first, second = scenarios
    case = _case(first)
    run = _run(first, case, person, PASS)
    sources.card["status"] = "ended"
    _review(first, case, run, "fail")
    _commit(sources, line, *changed)

    sources.card["status"] = None
    actor, token = in_attempt(second, line)
    _run(second, _case(second), actor, PASS, "pass", token)
    assert _look(second) == ("pass", fixed)

    sources.card["status"] = "ended"
    _review(first, case, run, "pass")
    assert _look(first) == ("pass", fixed)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_fail_on_the_flows_tree_passes_in_an_attempt_of_the_cards_line(scenarios, person, sources, line, in_attempt,
                                                                         changed, fixed):
    first, second = scenarios
    _run(first, _case(first), person, FAIL, "fail")
    _commit(sources, line, *changed)

    actor, token = in_attempt(second, line)
    _run(second, _case(second), actor, PASS, "pass", token)

    assert _look(second) == ("pass", fixed)


def test_the_difference_between_two_lines_is_no_fix(scenarios, sources, line, in_attempt):
    first, second = scenarios
    del sources.card["lines"][first["node_key"]]
    actor, token = in_attempt(first, sources.group)
    _run(first, _case(first), actor, PASS, "fail", token)

    actor, token = in_attempt(second, line)
    _run(second, _case(second), actor, PASS, "pass", token)

    assert _look(second) == ("pass", False)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_line_joined_later_leaves_what_is_told_of_its_fixes(scenarios, person, sources, line, in_attempt, changed,
                                                              fixed):
    first, second = scenarios
    _run(first, _case(first), person, FAIL)
    _commit(sources, line, *changed)
    actor, token = in_attempt(second, line)
    _run(second, _case(second), actor, PASS, "pass", token)

    sources.git(sources.group, "worktree", "remove", "--force", str(line))
    sources.git(sources.group, "branch", "-D", LINE)

    assert _look(second) == ("pass", fixed)


def test_the_join_of_a_line_alone_is_no_fix(scenarios, sources, line, in_attempt):
    first, second = scenarios
    actor, token = in_attempt(first, line)
    _run(first, _case(first), actor, PASS, "fail", token)
    del sources.card["lines"][second["node_key"]]
    sources.git(sources.group, "merge", "-q", "--ff-only", LINE)

    actor, token = in_attempt(second, sources.group)
    _run(second, _case(second), actor, PASS, "pass", token)

    assert _look(second) == ("pass", False)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_an_older_fail_is_passed_before_the_fix_is_committed(scenarios, person, sources, changed, fixed):
    first, second = scenarios
    (sources.group / ".git" / "info" / "exclude").write_text("local.cfg\n", encoding="utf-8")
    (sources.group / "local.cfg").write_text("x\n", encoding="utf-8")            # no commit tells of an ignored file
    case = _case(first)
    run = _run(first, case, person, PASS)
    sources.card["status"] = "ended"
    sources.card["ended_at"] = datetime(2026, 1, 1, tzinfo=timezone.utc)
    scenario_store.insert_review(case["case_id"], definition_version=1, verdict="fail", reviewer_kind="ai",
                                 exec_id=run["exec_id"])
    _change(sources.group, *changed)

    _review(first, case, run, "pass")
    assert _look(first) == ("pass", fixed)

    _commit(sources, sources.group, TESTS)
    sources.card["status"] = sources.card["ended_at"] = None
    _run(second, _case(second), person, PASS, "pass")
    assert _look(second) == ("pass", fixed)


def test_the_card_that_ran_later_is_the_later_card(scenarios, person, sources):
    made_first, ran_first = scenarios
    case = _case(ran_first)
    run = _run(ran_first, case, person, PASS, "pass")
    _run(made_first, _case(made_first), person, PASS, "fail")
    sources.card["status"] = "ended"
    _change(sources.group, CODE)

    _review(ran_first, case, run, "pass")

    assert _look(ran_first) == ("pass", False)


def test_a_failed_case_that_ran_well_again_is_not_asked_about_before_its_review(scenarios, person, sources):
    first, second = scenarios
    case = _case(first)
    _run(first, case, person, FAIL)
    new = {**ITEM, "case_label": "TC-002", "title": "Sign out"}
    with pytest.raises(HTTPException) as asked:
        service.register_cases(second, [new], by="ai", ask_retests=True)
    assert asked.value.status_code == 409

    _run(first, case, person, PASS)

    assert service.register_cases(second, [new], by="ai", ask_retests=True)[0]["case_label"] == "TC-002"
