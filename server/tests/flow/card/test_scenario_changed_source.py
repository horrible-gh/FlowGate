"""A test card whose source or case definition changed after its cases were run and judged: what the self-check, the end
of the review and the card AI do with a passed, failed, broken and unjudged case, and the changed files the execution
AI's request lists."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.runs import direct_mention
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import test_cycle
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_repo_sources, scenario_sources  # noqa: F401 -- fixtures
from testkit.seed import flow_card, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS = {"state": "done", "outcome": "pass"}
BROKEN = {"state": "broken", "broken_reason": "the page did not open"}
SKIPPED = {"state": "skipped", "skip_reason": "no such page"}
COMPLETE = ("pass", [])
LEFT_BROKEN = ("hold", ["TC-001"])      # nothing is left to run and TC-001 is broken: the review ends without a pass
API = "https://fg.test/flowgate/api/v1"
MAIN = "server/app/main.py"


class Card:
    """A running test card whose AI works in the card attempt ``att-1``."""

    def __init__(self, scenario, user, sources):
        self.scenario, self.sources = scenario, sources
        self.anchor = documents.get_by_id(scenario["anchor_doc_id"])
        token = tokens.issue_worker_token(self.anchor, user, action_scope="test_run")["token_id"]
        sources.bind(token, "att-1")
        self.token = {"token_id": token}
        self.actor = {"kind": "ai", "user_id": user["user_id"], "is_admin": True, "name": "AI", "card": True,
                      "ref": token}

    def case(self, label, result=None, verdict=None):
        case, = service.register_cases(self.scenario, [{"case_label": label, "title": label, **MANUAL}], by="ai")
        if result:
            self.run(case, result, verdict)
        return case

    def run(self, case, result=PASS, verdict=None):
        run, = service.start_runs(self.scenario, [case["case_id"]], self.actor, token=self.token)
        service.record_result(run, result, self.actor, token=self.token)
        if verdict:
            self.judge(case, run["exec_id"], verdict)
        return run["exec_id"]

    def judge(self, case, exec_id, verdict="fail"):
        service.record_reviews(self.scenario, [{"case_id": case["case_id"], "exec_id": exec_id, "verdict": verdict}],
                               reviewer_kind="ai", reviewer_name="reviewer")

    def edit(self, case, expected):
        """The case's expected result changes to ``expected``."""
        version = scenario_store.get_case(case["case_id"])["definition_version"]
        service.update_case(case, {"expected": expected, "expected_definition_version": version}, by="ai")

    def shown(self, case):
        """What the case shows: ``(run state, result of the review, reason to run again, the run)``."""
        case = scenario_store.get_case(case["case_id"])
        state = service.case_states(self.scenario, [case], measure=True)[case["case_id"]]
        return state["run_state"], state["review_result"], state["rerun_reason"], state["exec_id"]

    def left(self):
        """``{label: (execution, reason)}`` of the cases the self-check returns."""
        return {row["case_id"]: (row["execution"], row["reason"]) for row in test_cycle.open_cases(self.anchor)}

    def end(self):
        """What the end of the review comes to: ``(verdict or code, the labels it names)``."""
        found = test_cycle.review_end(self.anchor, None)
        if "code" in found:
            return found["code"], [case["case_id"] for case in found["cases"]]
        return found["verdict"], [finding["locus"] for finding in found["findings"] or []]

    def request(self, locale="en", **more):
        return direct_mention.build_direct_run_mention(doc=self.anchor, api_base_url=API, raw_token="tok",
                                                       locale=locale, **more)


@pytest.fixture
def scenario(card_flow, admin_user):  # noqa: F811
    node = flow_card.test_card(card_flow, admin_user)
    return service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])[0]


@pytest.fixture
def card(scenario, admin_user, scenario_sources):  # noqa: F811
    """The sources are stand-ins: ``card.sources.fingerprints["attempt"]`` is what the card's tree holds."""
    sources = scenario_sources()
    sources.card["status"] = "active"
    return Card(scenario, admin_user, sources)


@pytest.fixture
def repo(scenario, admin_user, scenario_repo_sources):  # noqa: F811
    """``(card, tree, git)``: the card on real repositories, its tree and ``git(*args)`` run in it."""
    sources = scenario_repo_sources()
    tree = sources.attempt("att-1")
    return SimpleNamespace(card=Card(scenario, admin_user, sources), tree=tree,
                           git=lambda *args: sources.git(tree, *args))


# ── the self-check and the end of the review ──

@pytest.mark.parametrize("result", [PASS, SKIPPED], ids=["done", "skipped"])
def test_a_pass_stands_on_a_changed_source(card, result):
    card.case("TC-001", result, "pass")
    card.sources.fingerprints["attempt"] = "f2"

    assert card.left() == {} and card.end() == COMPLETE
    assert test_cycle.every_case_judged(card.anchor) is True


@pytest.mark.parametrize("result, verdict, shown", [
    (PASS, "fail", "done"), (SKIPPED, "fail", "skipped"), (BROKEN, "fail", "broken"), (BROKEN, None, "broken")],
    ids=["fail", "skipped and failed", "broken and failed", "broken"])
def test_a_fail_or_a_broken_run_is_left_until_it_runs_on_the_changed_source(card, result, verdict, shown):
    case = card.case("TC-001", result, verdict)
    card.sources.fingerprints["attempt"] = "f2"

    assert card.left() == {"TC-001": (shown, service.RERUN_SOURCE)}
    assert card.end() == ("issues", ["TC-001"])
    assert test_cycle.every_case_judged(card.anchor) is False

    exec_id = card.run(case)
    assert card.left() == {} and card.end() == (test_cycle.CASE_REVIEWS_MISSING, ["TC-001"])
    card.judge(case, exec_id)
    assert card.left() == {} and card.end() == LEFT_BROKEN   # failed again on this source: judged, not run once more


def test_a_failed_case_with_its_remark_open_is_left_only_when_the_source_changes(card):
    case = card.case("TC-001", PASS, "fail")
    service.add_remark(card.scenario, case, {"text": "the total is off"}, author_kind="ai", author_name="reviewer")
    assert card.end() == LEFT_BROKEN
    card.sources.fingerprints["attempt"] = "f2"

    assert card.end() == ("issues", ["TC-001"])


def test_a_case_with_no_verdict_or_another_definition_is_a_rerun(card):
    card.case("TC-001", PASS)
    changed = card.case("TC-002", PASS, "pass")
    card.sources.fingerprints["attempt"] = "f2"
    service.update_case(changed, {"expected": "two lists", "expected_definition_version": 1}, by="ai")

    assert card.left() == {"TC-001": (service.RERUN, service.RERUN_SOURCE),
                           "TC-002": (service.RERUN, service.RERUN_DEFINITION)}


def test_a_source_that_cannot_be_measured_keeps_no_pass(card):
    card.case("TC-001", PASS, "pass")
    card.sources.fingerprints["attempt"] = None

    assert card.left() == {"TC-001": (service.RERUN, service.RERUN_UNVERIFIABLE)}
    assert card.end() == ("issues", ["TC-001"])


# ── a case edited after it ran ──

@pytest.mark.parametrize("result, state", [(PASS, "done"), (SKIPPED, "skipped")], ids=["done", "skipped"])
def test_an_edited_failed_case_stays_shown_as_failed_until_it_runs_again(card, result, state):
    case = card.case("TC-001")
    old = card.run(case, result, "fail")
    for expected in ("two rows", "three rows"):                # the same after a second edit
        card.edit(case, expected)
        assert card.shown(case) == (state, "fail", service.RERUN_DEFINITION, old)
        assert card.left() == {"TC-001": (state, service.RERUN_DEFINITION)}      # shown only: it has to run again
        assert card.end() == ("issues", ["TC-001"]) and test_cycle.every_case_judged(card.anchor) is False
    with pytest.raises(HTTPException) as refused:
        card.judge(case, old, "pass")
    assert refused.value.status_code in (409, 422) and card.shown(case)[1] == "fail"

    new = card.run(case)

    assert card.shown(case) == ("done", "waiting", None, new) and card.left() == {}
    assert card.end() == (test_cycle.CASE_REVIEWS_MISSING, ["TC-001"])


@pytest.mark.parametrize("result, verdict", [(PASS, "pass"), (BROKEN, "fail"), (BROKEN, None), (PASS, None)],
                         ids=["passed", "broken and failed", "broken", "not judged"])
def test_any_other_edited_case_is_shown_as_not_run(card, result, verdict):
    case = card.case("TC-001", result, verdict)
    card.edit(case, "two rows")

    assert card.shown(case)[0] == service.RERUN and card.shown(case)[2] == service.RERUN_DEFINITION
    assert card.end() == ("issues", ["TC-001"])


def test_an_edited_failed_case_on_a_changed_source_is_still_shown_as_failed(card):
    case = card.case("TC-001", PASS, "fail")
    card.edit(case, "two rows")
    card.sources.fingerprints["attempt"] = "f2"

    assert card.shown(case)[:3] == ("done", "fail", service.RERUN_DEFINITION)
    assert card.end() == ("issues", ["TC-001"])


# ── the card AI runs the cases it picked ──

def test_only_the_picked_case_runs_again_and_waits_for_a_new_verdict(card):
    picked, other = card.case("TC-001", PASS, "pass"), card.case("TC-002", PASS, "pass")
    with pytest.raises(HTTPException) as refused:
        card.run(picked)
    assert (refused.value.status_code, refused.value.detail) == (
        409, {"error": service.CASE_ALREADY_JUDGED, "case_ids": [picked["case_id"]]})
    card.sources.fingerprints["attempt"] = "f2"

    card.run(picked)

    states = service.case_states(card.scenario, [picked, other], measure=True)
    assert [states[case["case_id"]]["review_result"] for case in (picked, other)] == ["waiting", "pass"]
    assert card.left() == {} and card.end() == (test_cycle.CASE_REVIEWS_MISSING, ["TC-001"])


# ── the changed source in the execution AI's request ──

HEADS = {"en": "The source changed after some cases passed", "ko": "합격한 뒤 소스가 바뀐 케이스가 있다"}
DUE = {"en": "The source changed, so these cases have to run again: ", "ko": "소스가 바뀌어 반드시 다시 실행할 케이스: "}
MAY_LACK = "a changed file may be missing here"
IGNORED = "server/app/local.cfg"


def _label(case):
    return f"{case['case_label']} [{case['case_id']}]"


def _write(tree, name, text):
    (tree / name).write_text(text, encoding="utf-8")


def _listed(text):
    """The files the request lists (the notes among them end with a full stop)."""
    section = text[text.index(HEADS["en"]):text.index("## Records")]
    return [line[6:] for line in section.splitlines() if line.startswith("    - ") and not line.endswith(".")]


@pytest.fixture
def ignoring(repo):
    """``repo`` whose Git ignores ``IGNORED``, a file the source measurement counts."""
    _write(repo.tree, ".gitignore", "local.cfg\n")
    repo.git("add", ".gitignore")
    repo.git("commit", "-q", "-m", "ignore")
    return repo


@pytest.mark.parametrize("locale", ["en", "ko"])
def test_the_request_lists_the_files_changed_since_the_passed_cases_ran(repo, locale):
    first, second = repo.card.case("TC-001", PASS, "pass"), repo.card.case("TC-002", PASS, "pass")
    commit = repo.git("rev-parse", "HEAD")
    unchanged = repo.card.request(locale)
    assert HEADS[locale] not in unchanged and DUE[locale] not in unchanged   # nothing changed: nothing is told
    _write(repo.tree, MAIN, "print('b')\n")
    repo.git("commit", "-q", "-am", "committed")
    _write(repo.tree, "run.sh", "#!/bin/sh\necho bye\n")
    _write(repo.tree, "new page.txt", "untracked\n")
    _write(repo.tree, ".env", "KEY=1\n")                           # the exclusion policy leaves it out

    for more in ({}, {"self_check_case_ids": ["TC-003"]}):         # the first request and a self-check return
        text = repo.card.request(locale, **more)
        section = text[text.index(HEADS[locale]):text.index("## Records")]
        assert f"{_label(first)}, {_label(second)}" in section and commit[:12] in section
        assert [line.strip()[2:] for line in section.splitlines() if line.startswith("    - ")] == [
            "new page.txt", "run.sh", MAIN]
        assert f'{API}/test-scenarios/{repo.card.scenario["scenario_id"]}/runs {{"case_ids": [...]}}' in section
    assert HEADS["en"] in direct_mention.scenario_rework_mention(repo.card.anchor, API, "tok", "wrong", "en")

    repo.card.run(first)                                           # run on this source: only the other one is listed
    section = repo.card.request(locale).split(HEADS[locale])[1].split("## Records")[0]
    assert _label(second) in section and _label(first) not in section


def test_cases_run_on_different_commits_are_listed_apart(repo):
    first = repo.card.case("TC-001", PASS, "pass")
    _write(repo.tree, MAIN, "print('b')\n")
    repo.git("commit", "-q", "-am", "second")
    second = repo.card.case("TC-002", PASS, "pass")
    _write(repo.tree, "run.sh", "#!/bin/sh\necho bye\n")

    section = repo.card.request().split(HEADS["en"])[1].split("## Records")[0]
    of_first, of_second = section[section.index(_label(first)):].split(_label(second))

    assert MAIN in of_first and "run.sh" in of_first
    assert MAIN not in of_second and "run.sh" in of_second


def test_a_run_made_with_uncommitted_changes_says_that_a_file_may_be_missing(repo):
    _write(repo.tree, MAIN, "print('not committed')\n")
    repo.card.case("TC-001", PASS, "pass")
    _write(repo.tree, MAIN, "print('a')\n")                        # back to the commit: no comparison shows it
    assert "The changed files cannot be listed" in repo.card.request()
    _write(repo.tree, "run.sh", "#!/bin/sh\necho bye\n")

    text = repo.card.request()

    assert _listed(text) == ["run.sh"] and MAY_LACK in text


def test_a_file_git_ignores_is_listed_with_a_tracked_one(ignoring):
    ignoring.card.case("TC-001", PASS, "pass")
    _write(ignoring.tree, MAIN, "print('b')\n")
    _write(ignoring.tree, IGNORED, "port = 1\n")
    assert ignoring.git("status", "--porcelain", "--untracked-files=all") == "M " + MAIN     # Git does not tell it

    text = ignoring.card.request()

    assert _listed(text) == [IGNORED, MAIN] and MAY_LACK not in text      # all of the change: nothing is missing


def test_a_run_made_with_an_ignored_file_says_that_a_file_may_be_missing(ignoring):
    _write(ignoring.tree, IGNORED, "port = 1\n")
    case = ignoring.card.case("TC-001", PASS, "pass")
    assert service.latest_run(case)["source_dirty"] == 0                  # clean for Git, yet not the commit's files
    _write(ignoring.tree, MAIN, "print('b')\n")
    _write(ignoring.tree, IGNORED, "port = 2\n")
    text = ignoring.card.request()
    assert _listed(text) == [IGNORED, MAIN] and MAY_LACK in text

    (ignoring.tree / IGNORED).unlink()                                    # gone now, and the commit never held it

    text = ignoring.card.request()
    assert _listed(text) == [MAIN] and MAY_LACK in text


@pytest.mark.parametrize("locale, always, passed_only", [
    ("en", "always run it again, with no review remark and whether or not the change seems to concern it",
     "do not run the other passed cases, not even as an extra check"),
    ("ko", "검수 지적이 없거나 바뀐 파일과 관련이 없어 보여도 반드시 다시 실행한다", "확인 삼아 함께 실행하지도 않는다")])
def test_a_mixed_scenario_tells_the_cases_to_run_again_from_the_passed_ones_to_pick(repo, locale, always, passed_only):
    passed = repo.card.case("TC-001", PASS, "pass")
    due = [repo.card.case("TC-002", PASS, "fail"), repo.card.case("TC-003", SKIPPED, "fail"),
           repo.card.case("TC-004", BROKEN)]                              # none has a remark
    repo.card.case("TC-005")                                              # never run: left, but not for the source
    _write(repo.tree, MAIN, "print('b')\n")

    def requests():
        return (repo.card.request(locale), repo.card.request(locale, self_check_case_ids=["TC-002"]),
                direct_mention.scenario_rework_mention(repo.card.anchor, API, "tok", "wrong", locale))

    for text in requests():
        told = next(line for line in text.splitlines() if DUE[locale] in line)
        assert ", ".join(_label(case) for case in due) + ". " in told
        assert _label(passed) not in told and "TC-005" not in told
        section = text[text.index(HEADS[locale]):text.index("## Records")]
        assert _label(passed) in section and f"    - {MAIN}\n" in section and passed_only in section
        assert not any(_label(case) in section for case in due)
        assert always in text
    assert set(repo.card.left()) == {"TC-002", "TC-003", "TC-004", "TC-005"}    # what the self-check returns

    for case in due:
        repo.card.run(case)
    for text in requests():
        assert DUE[locale] not in text and HEADS[locale] in text


def test_a_failed_case_is_told_to_run_again_without_a_passed_one(card):
    case = card.case("TC-001", PASS, "fail")
    card.sources.fingerprints["attempt"] = "f2"

    text = card.request()

    assert DUE["en"] + _label(case) in text and HEADS["en"] not in text


@pytest.mark.parametrize("locale, told", [("en", "The changed files cannot be listed"),
                                          ("ko", "바뀐 파일 목록을 만들 수 없다")])
def test_the_request_says_when_the_changed_files_cannot_be_listed(card, locale, told):
    case = card.case("TC-001", PASS, "pass")
    card.sources.fingerprints["attempt"] = "f2"

    text = card.request(locale)

    assert HEADS[locale] in text and _label(case) in text and told in text
