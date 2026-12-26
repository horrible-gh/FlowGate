"""Test card scenario window: a run recorded after its card ended gets no review any more, so its own outcome is the
case's result: a pass is a pass (after a fix when the code was fixed since the fail), a fail is a fail. While the card
runs the case waits for its review as before."""
import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources  # noqa: F401 -- fixture
from testkit.seed import flow_card, tokens

ITEM = {"case_label": "TC-001", "title": "Sign in", "check_method": "manual", "checker": "ai",
        "procedure": "open the page", "expected": "a list"}
PASS, FAIL = {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"}
SKIPPED = {"state": "skipped", "skip_reason": "no device"}
BROKEN = {"state": "broken", "broken_reason": "the page did not open"}
CODE, TESTS = "server/app/main.py", "tests/test_a.py"


@pytest.fixture
def sources(scenario_repo_sources):  # noqa: F811
    return scenario_repo_sources()


@pytest.fixture
def scenario(card_flow, admin_user):  # noqa: F811
    node = flow_card.test_card(card_flow, admin_user)
    return service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])[0]


@pytest.fixture
def case(scenario):
    row, = service.register_cases(scenario, [ITEM], by="ai")
    return row


@pytest.fixture
def chat(admin_user):
    """The AI of the Flow's chat: it works in no card attempt."""
    return {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": False,
            "ref": admin_user["user_id"]}


@pytest.fixture
def judged_in_card(scenario, case, sources, admin_user):
    """``judged_in_card(verdict)``: the card runs the case in its attempt, its review judges it and the card ends."""
    def run(verdict):
        token = {"token_id": tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                                       action_scope="test_run")["token_id"]}
        sources.attempt("att-1")
        sources.bind(token["token_id"], "att-1")
        sources.card["status"] = "active"
        _run(scenario, case, {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI",
                              "card": True, "ref": token["token_id"]}, PASS, verdict, token)
        sources.end("att-1", sources.git(sources.group, "rev-parse", "HEAD"))
        sources.card["status"] = "ended"
    return run


def _run(scenario, case, actor, result, verdict=None, token=None):
    run, = service.start_runs(scenario, [case["case_id"]], actor, token=token)
    service.record_result(run, result, actor, token=token)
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


@pytest.mark.parametrize("before, changed, result, shown", [
    pytest.param("fail", [CODE], PASS, ("pass", True), id="fail, code fixed, passes"),
    pytest.param("fail", [TESTS], PASS, ("pass", False), id="fail, only a test file fixed, passes"),
    pytest.param("fail", [CODE], FAIL, ("fail", False), id="fail, fails again"),
    pytest.param("pass", [CODE], PASS, ("pass", False), id="pass, passes again"),
    pytest.param("pass", [CODE], FAIL, ("fail", False), id="pass, fails now"),
])
def test_a_result_recorded_after_the_card_ended_is_the_cases_result(
        client, scenario, case, sources, chat, judged_in_card, before, changed, result, shown):
    judged_in_card(before)
    assert _look(scenario) == (before, False)
    _change(sources.group, *changed)

    _run(scenario, case, chat, result)

    assert _look(scenario) == shown
    one = client.get(f"/api/v1/test-cases/{case['case_id']}").json()["current"]
    assert (one["review_result"], one["passed_after_fix"]) == shown


@pytest.mark.parametrize("result", [SKIPPED, BROKEN], ids=["skipped", "broken"])
def test_a_case_skipped_or_broken_after_the_card_ended_has_no_result(scenario, case, chat, judged_in_card, result):
    judged_in_card("fail")

    _run(scenario, case, chat, result)

    assert _look(scenario) == ("waiting", False)


def test_a_case_never_run_stays_not_run_once_the_card_ended(scenario, case, sources):
    sources.card["status"] = "ended"

    assert _look(scenario) == ("unreviewed", False)


@pytest.mark.parametrize("status", ["active", None], ids=["running", "never opened"])
def test_a_result_waits_for_its_review_while_the_card_has_not_ended(scenario, case, sources, chat, status):
    sources.card["status"] = status
    _run(scenario, case, chat, PASS)

    assert _look(scenario) == ("waiting", False)

    sources.card["status"] = "ended"
    assert _look(scenario) == ("pass", False)
    sources.card["status"] = status                       # the card was started again: its review judges the run
    assert _look(scenario) == ("waiting", False)
