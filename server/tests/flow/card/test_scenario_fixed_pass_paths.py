"""Test card scenario window: a case that failed, whose code changed since and that passes now came after a fix
(``passed_after_fix``), whatever way it came to pass -- judged again on the same run, tested again under another name,
split into cases of the same card, or failed without a run. A card's AI answers which fail a new case tests again."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources  # noqa: F401 -- fixture
from testkit.seed import cards, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
CODE, TESTS = "server/app/main.py", "tests/test_a.py"
CHANGES = [pytest.param([CODE], True, id="code fixed"), pytest.param([TESTS], False, id="only a test file fixed"),
           pytest.param([], False, id="nothing fixed")]


@pytest.fixture
def scenarios(card_flow, admin_user):  # noqa: F811
    """The scenarios of two test cards of one Flow, in the order they are run."""
    nodes = cards.add_cards(card_flow, admin_user, ["First", "Second"], node_type="document", doc_type="TS")
    return [service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])[0]
            for node in nodes]


@pytest.fixture
def sources(scenario_repo_sources):  # noqa: F811
    return scenario_repo_sources()


@pytest.fixture
def person(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


@pytest.fixture
def worker(scenarios, admin_user, api_client):
    """``worker(scenario)``: an HTTP client with the token of the scenario card's execution AI."""
    def client(scenario):
        anchor = documents.get_by_id(scenario["anchor_doc_id"])
        return api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])
    return client


def _item(label="TC-001", title="Sign in", **fields):
    return {"case_label": label, "title": title, **MANUAL, **fields}


def _case(scenario, *args, **fields):
    row, = service.register_cases(scenario, [_item(*args, **fields)], by="ai")
    return row


def _review(scenario, case, run, verdict):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run and run["exec_id"],
                                       "verdict": verdict}], reviewer_kind="ai", reviewer_name="reviewer")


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


def _look(scenario, case):
    view = service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))
    current = next(row["current"] for row in view["cases"] if row["case_id"] == case["case_id"])
    return current["review_result"], current["passed_after_fix"]


def _post(client, scenario, *items, **headers):
    return client.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/cases", json={"cases": list(items)},
                       headers=headers)


# ── the ways a fail becomes a pass ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("result", [PASS, FAIL], ids=["the review failed it", "the run failed too"])
@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_fail_judged_a_pass_on_the_same_run_of_an_ended_card(scenarios, person, sources, result, changed, fixed):
    first, second = scenarios
    case = _case(first)
    run = _run(first, case, person, result, "fail")
    sources.card["status"] = "ended"
    _change(sources.group, *changed)

    _review(first, case, run, "pass")
    assert _look(first, case) == ("pass", fixed)

    sources.card["status"] = None
    if not fixed:
        _change(sources.group, CODE)            # a verdict only put right is no fail of the code, also not later on
    again = _case(second)
    _run(second, again, person, PASS, "pass")
    assert _look(second, again) == ("pass", fixed)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_case_failed_without_a_run_that_passes_later(scenarios, person, sources, changed, fixed):
    first, _second = scenarios
    case = _case(first)
    _review(first, case, None, "fail")
    _change(sources.group, *changed)

    _run(first, case, person, PASS, "pass")

    assert _look(first, case) == ("pass", fixed)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_failed_case_split_into_cases_of_the_same_card(scenarios, person, sources, changed, fixed):
    first, _second = scenarios
    failed = _case(first)
    _run(first, failed, person, PASS, "fail")
    _change(sources.group, *changed)

    parts = [_case(first, label, label, retest_of=failed["case_id"]) for label in ("TC-002", "TC-003")]
    for part in parts:
        _run(first, part, person, PASS, "pass")

    assert [_look(first, part) for part in parts] == [("pass", fixed)] * 2


def test_a_removed_case_tested_again_under_its_name_in_a_later_card(scenarios, person, sources):
    first, second = scenarios
    failed = _case(first)
    _run(first, failed, person, PASS, "fail")
    service.remove_case(failed, by="ai")
    _change(sources.group, CODE)

    again = _case(second)
    _run(second, again, person, PASS, "pass")

    assert _look(second, again) == ("pass", True)


def test_a_later_cards_fail_leaves_an_earlier_cards_pass_judged_again_as_it_was(scenarios, person, sources):
    first, second = scenarios
    case, later = _case(first), _case(second)
    run = _run(first, case, person, PASS, "pass")
    _run(second, later, person, PASS, "fail")
    sources.card["status"] = "ended"
    _change(sources.group, CODE)

    _review(first, case, run, "pass")

    assert _look(first, case) == ("pass", False)


@pytest.mark.parametrize("changed, fixed", CHANGES)
def test_a_difference_between_the_attempts_tree_and_the_flows_is_no_fix(scenarios, admin_user, sources, changed,
                                                                         fixed):
    first, _second = scenarios
    anchor = documents.get_by_id(first["anchor_doc_id"])
    token = tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["token_id"]
    tree = sources.attempt("att-1")
    sources.bind(token, "att-1")
    _change(tree, CODE)                          # the attempt's own tree is not the Flow's
    actor = {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True, "ref": token}
    case = _case(first)
    run = _run(first, case, actor, PASS, "fail", token={"token_id": token})
    sources.end("att-1", sources.git(sources.group, "rev-parse", "HEAD"))
    sources.card["status"] = "ended"
    _change(sources.group, *changed)

    _review(first, case, run, "pass")

    assert _look(first, case) == ("pass", fixed)


# ── verdicts kept before their source was ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("attempt_id", ["att-1", None], ids=["run in a card attempt", "run on the Flow's tree"])
@pytest.mark.parametrize("path, hour, fixed", [
    pytest.param(CODE, 2, True, id="code fixed between the verdicts"),
    pytest.param(TESTS, 2, False, id="a test file fixed between the verdicts"),
    pytest.param(CODE, 4, False, id="code changed after the pass"),
])
def test_an_older_verdict_is_compared_by_the_flows_commit_of_its_time(scenarios, sources, monkeypatch, attempt_id, path,
                                                                      hour, fixed):
    start = datetime.now(timezone(timedelta(hours=9))).replace(microsecond=0)

    def at(hours):
        return (start + timedelta(hours=hours)).isoformat()

    first, _second = scenarios
    case = _case(first)
    run, _made = scenario_store.insert_run(
        case["case_id"], definition_version=1, actor_kind="ai", attempt_id=attempt_id, state="done", outcome="pass",
        started_at=at(0.5), finished_at=at(0.6), source_commit=sources.git(sources.group, "rev-parse", "HEAD"),
        source_dirty=False)
    sources.card.update(status="ended", ended_at=start + timedelta(hours=1.5))
    _change(sources.group, path)
    monkeypatch.setenv("GIT_COMMITTER_DATE", at(hour))
    sources.git(sources.group, "commit", "-q", "-a", "-m", "change")
    for verdict, hours in (("fail", 1), ("pass", 3)):
        scenario_store.insert_review(case["case_id"], definition_version=1, verdict=verdict, reviewer_kind="ai",
                                     exec_id=run["exec_id"], at=at(hours))

    assert _look(first, case) == ("pass", fixed)


# ── which fail a new case tests again ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", ["a later card", "the same card"])
@pytest.mark.parametrize("removed", [False, True], ids=["failed case kept", "failed case removed"])
def test_a_cards_ai_answers_which_fail_a_new_case_tests_again(scenarios, person, sources, worker, where, removed):
    first, second = scenarios
    scenario = second if where == "a later card" else first
    failed = _case(first)
    _run(first, failed, person, PASS, "fail")
    if removed:
        service.remove_case(failed, by="ai")
    _change(sources.group, CODE)
    client = worker(scenario)

    asked = _post(client, scenario, _item("TC-008", "Lines stay on the screen"))

    assert asked.status_code == 409 and asked.json()["error"] == service.RETEST_ANSWER_REQUIRED, asked.text
    assert asked.json()["case_labels"] == ["TC-008"]
    listed, = asked.json()["failed_cases"]
    assert (listed["case_id"], listed["case_label"], listed["title"]) == (failed["case_id"], "TC-001", "Sign in")
    assert "First" in listed["card"]
    assert scenario_store.get_case_by_label(scenario["scenario_id"], "TC-008") is None

    answered = _post(client, scenario, _item("TC-008", "Lines stay on the screen", retest_of=failed["case_id"]),
                     _item("TC-009", "Something new", retest_of="none"))
    assert answered.status_code == 201, answered.text
    again, new = answered.json()["cases"]
    assert (again["retest_of"], new["retest_of"]) == (failed["case_id"], None)
    for case in (again, new):
        _run(scenario, case, person, PASS, "pass")
    assert (_look(scenario, again), _look(scenario, new)) == (("pass", True), ("pass", False))
    assert _post(client, scenario, _item("TC-010", "Another one")).status_code == 201      # no fail is left


def test_a_case_that_needs_no_answer_is_registered_at_once(scenarios, person, sources, worker, api_client, admin_user):
    first, second = scenarios
    client = worker(second)
    kept = {"Idempotency-Key": "k-1"}
    assert _post(client, second, _item("TC-100", "Before any fail"), **kept).status_code == 201
    _run(first, _case(first), person, FAIL)

    assert _post(client, second, _item("TC-100", "Before any fail"), **kept).status_code == 201     # sent again
    assert _post(client, second, _item("TC-100", "Before any fail")).status_code == 201             # already there
    assert _post(client, second, _item()).status_code == 201                                       # the same name
    assert _post(client, second, _item("TC-101", "New")).status_code == 409
    assert _post(api_client(admin_user), second, _item("TC-101", "New")).status_code == 201         # a person


def test_a_registered_case_is_linked_to_the_fail_it_tested_again(scenarios, person, sources, api_client, admin_user):
    first, second = scenarios
    failed = _case(first)
    _run(first, failed, person, PASS, "fail")
    _change(sources.group, CODE)
    case = _case(second, "TC-008", "Lines stay on the screen")
    _run(second, case, person, PASS, "pass")
    sources.card["status"] = "ended"
    client, address = api_client(admin_user), f"/api/v1/test-cases/{case['case_id']}"
    assert _look(second, case) == ("pass", False)

    linked = client.patch(address, json={"retest_of": failed["case_id"]})

    assert linked.status_code == 200, linked.text
    assert (linked.json()["case"]["retest_of"], linked.json()["case"]["definition_version"]) == (failed["case_id"], 1)
    assert _look(second, case) == ("pass", True)
    for wrong in (case["case_id"], "tc_none", 7):
        assert client.patch(address, json={"retest_of": wrong}).status_code == 422
    assert client.patch(address, json={"retest_of": "none"}).json()["case"]["retest_of"] is None
    assert _look(second, case) == ("pass", False)


def test_a_case_cannot_name_a_case_of_another_flow_or_none_at_all(scenarios):
    with pytest.raises(HTTPException) as refused:
        _case(scenarios[0], retest_of="tc_of_another_flow")
    assert refused.value.status_code == 422 and refused.value.detail["field"] == "retest_of"
