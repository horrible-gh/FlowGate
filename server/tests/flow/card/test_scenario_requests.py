"""Test card scenario service (F198-4 design 3.2, 5.1, 5.2): a request sent again with its idempotency key, two
concurrent starts, whose run a result or a file is for, and the source a manual result is recorded on."""
import pytest

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import (  # noqa: F401 -- fixtures
    scenario_concurrent, scenario_repo_sources, scenario_sources)
from testkit.seed import flow_card, tokens

CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS = {"state": "done", "outcome": "pass"}


def _case(label, definition, **more):
    return {"case_label": label, "title": label, **definition, **more}


@pytest.fixture
def flow(card_flow):
    return card_flow


@pytest.fixture
def card(flow, admin_user):
    return flow_card.test_card(flow, admin_user)


@pytest.fixture
def scenario(flow, card, admin_user):
    row, made = service.ensure_scenario(flow["group_id"], card["node_key"], by=admin_user["user_id"])
    assert made
    return row


@pytest.fixture
def actor(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _refused(call, *args, **kwargs):
    with pytest.raises(service.HTTPException) as refused:
        call(*args, **kwargs)
    return refused.value.status_code, refused.value.detail["error"]


def _change_seq(scenario):
    return scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]


# ── 5.1 / 5.2 a request sent again ─────────────────────────────────────────────────────────────────────────────────

def _card_actor(admin_user, token_id):
    return {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True,
            "ref": token_id}


def _card_token(scenario, admin_user):
    return tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                     action_scope="test_run")["token_id"]


def test_cases_sent_again_with_their_key_are_the_cases_stored_also_after_a_change(scenario):
    first, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai", idempotency_key="c-1")
    service.update_case(first, {"expected": "two lists", "expected_definition_version": 1}, by="ai")

    again = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai", idempotency_key="c-1")

    assert [(row["case_id"], row["definition_version"], row["replayed"]) for row in again] == [
        (first["case_id"], 2, True)]
    assert _refused(service.register_cases, scenario, [_case("TC-002", MANUAL)], by="ai",
                    idempotency_key="c-1") == (409, service.KEY_CONFLICT)
    assert [case["case_label"] for case in scenario_store.list_cases(scenario["scenario_id"])] == ["TC-001"]


def test_a_result_sent_again_is_the_stored_one_and_another_result_is_refused(scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.record_result(run, PASS, actor, idempotency_key="r-1")
    seq = _change_seq(scenario)

    def ended():
        return scenario_store.get_run(run["exec_id"])

    again = service.record_result(ended(), PASS, actor, idempotency_key="r-1")
    assert again["replayed"] and (again["state"], again["outcome"]) == ("done", "pass")
    assert _refused(service.record_result, ended(), {"state": "done", "outcome": "fail"}, actor,
                    idempotency_key="r-1") == (409, service.KEY_CONFLICT)
    assert service.record_result(ended(), PASS, actor)["replayed"]          # the very same result, no key
    assert _refused(service.record_result, ended(), {"state": "done", "outcome": "fail"}, actor) == (
        409, "run_finished")
    assert ended()["outcome"] == "pass" and _change_seq(scenario) == seq


def test_two_concurrent_starts_of_one_case_make_one_run(scenario, actor, scenario_concurrent):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")

    with scenario_concurrent(lambda: service.start_runs(scenario, [manual["case_id"]], actor)) as other:
        run, = service.start_runs(scenario, [manual["case_id"]], actor)

    assert "result" not in other and other["error"].detail["error"] == service.RUN_IN_PROGRESS
    assert [row["exec_id"] for row in scenario_store.list_runs(manual["case_id"])] == [run["exec_id"]]


def test_an_open_cases_start_sent_again_gets_its_runs_after_they_ended(scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, None, actor, idempotency_key="s-1", open_cases_only=True)
    service.record_result(run, PASS, actor)

    again = service.start_runs(scenario, None, actor, idempotency_key="s-1", open_cases_only=True)

    assert [(row["exec_id"], row["state"], row["replayed"]) for row in again] == [(run["exec_id"], "done", True)]
    assert _refused(service.start_runs, scenario, [manual["case_id"]], actor, idempotency_key="s-1") == (
        409, service.KEY_CONFLICT)
    assert _refused(service.start_runs, scenario, None, actor, open_cases_only=True) == (422, "no_open_cases")
    assert len(scenario_store.list_runs(manual["case_id"])) == 1


def test_a_code_start_sent_again_while_it_runs_gets_its_runs(scenario, actor):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    run, = service.start_runs(scenario, [code["case_id"]], actor, idempotency_key="s-2")

    again, = service.start_runs(scenario, [code["case_id"]], actor, idempotency_key="s-2")

    assert (again["exec_id"], again["engine_job_id"], again["replayed"]) == (run["exec_id"], run["engine_job_id"], True)
    assert len(scenario_store.list_runs(code["case_id"])) == 1


# ── 3.2 / 5.1 whose run it is ──────────────────────────────────────────────────────────────────────────────────────

def test_only_the_card_attempt_that_started_a_run_records_it_or_adds_to_it(scenario, admin_user, scenario_sources):
    sources = scenario_sources()
    mine, later, other = (_card_token(scenario, admin_user) for _ in range(3))
    sources.bind(mine, "att-1")
    sources.bind(later, "att-1")       # a new token of the same card attempt
    sources.bind(other, "att-2")
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], _card_actor(admin_user, mine), token={"token_id": mine})
    assert (run["actor_ref"], run["attempt_id"]) == (mine, "att-1")

    stranger = _card_actor(admin_user, other)
    assert _refused(service.record_result, run, PASS, stranger, token={"token_id": other}) == (
        403, service.RUN_NOT_YOURS)
    assert _refused(service.upload_evidence, run, filename="a.txt", data=b"x", kind="screenshot", actor=stranger,
                    token={"token_id": other}) == (403, service.RUN_NOT_YOURS)

    done = service.record_result(run, PASS, _card_actor(admin_user, later), token={"token_id": later})

    binding = done["basis_detail"]["binding"]
    assert (done["state"], binding["execution_token_id"], binding["submission"]) == ("done", mine, "manual")
    assert binding["group_case_basis_id"] and done["basis_id"]


def test_an_external_result_is_the_external_checkers_run_its_own_person_started(scenario, admin_user):
    person = {"kind": "external", "user_id": admin_user["user_id"], "name": "p", "card": False,
              "ref": admin_user["user_id"]}
    external, ai = service.register_cases(scenario, [_case("TC-001", {**MANUAL, "checker": "external"}),
                                                     _case("TC-002", MANUAL)], by="ai")
    assert _refused(service.start_runs, scenario, [ai["case_id"]], person) == (403, "external_checker_only")
    run, = service.start_runs(scenario, [external["case_id"]], person)

    assert _refused(service.record_result, run, PASS, {**person, "ref": "someone-else"}) == (
        403, service.RUN_NOT_YOURS)
    assert service.record_result(run, PASS, person)["outcome"] == "pass"


# ── 3.2 the source a manual result is recorded on ─────────────────────────────────────────────────────────────────

def test_a_manual_result_whose_source_cannot_be_measured_is_refused(scenario, actor, admin_user, scenario_sources):
    sources = scenario_sources()
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)

    sources.fingerprints["group"] = None
    assert _refused(service.record_result, run, PASS, actor) == (409, service.BASIS_UNAVAILABLE)
    assert scenario_store.get_run(run["exec_id"])["state"] == "running"
    sources.fingerprints["group"] = "f1"
    done = service.record_result(scenario_store.get_run(run["exec_id"]), PASS, actor)
    assert done["basis_id"] and done["source_commit"] == "rev-f1"

    token = _card_token(scenario, admin_user)
    sources.bind(token, "att-1")
    card = _card_actor(admin_user, token)
    second, = service.start_runs(scenario, [manual["case_id"]], card, token={"token_id": token})
    sources.fingerprints["attempt"] = None
    assert _refused(service.record_result, second, PASS, card, token={"token_id": token}) == (
        409, service.BASIS_UNAVAILABLE)
    assert scenario_store.get_run(second["exec_id"])["state"] == "running"


def test_a_run_made_on_another_source_waits_for_a_new_run_and_takes_no_verdict(scenario, actor, scenario_sources):
    """A person's run of a card that has not ended (never opened here) is judged against the Group worktree."""
    sources = scenario_sources()
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.record_result(run, PASS, actor)
    service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")

    sources.fingerprints["group"] = "f2"

    state = service.case_states(scenario, [manual], measure=True)[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"], state["review_result"]) == (
        service.RERUN, service.RERUN_SOURCE, service.REVIEW_WAITING)
    assert state["review"] is None and state["previous_review"]["verdict"] == "pass"
    assert state["previous_run"]["exec_id"] == run["exec_id"]
    with pytest.raises(service.HTTPException) as refused:
        service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"],
                                           "verdict": "fail"}], reviewer_kind="ai", reviewer_name="r")
    assert refused.value.detail["error"] == service.CASE_RUN_STALE and refused.value.detail["basis_state"] == "stale"
    assert len(scenario_store.list_reviews(manual["case_id"])) == 1


def test_a_card_that_ended_keeps_its_runs_whatever_its_source_holds_now(scenario, admin_user, scenario_sources):
    """A run made in the card attempt's own tree keeps its result and review once that attempt ended:
    never a rerun for an unverifiable source because the tree is no longer the attempt's, nor for a source that
    changed since -- the commit it left or the Group worktree. Only a changed case definition asks for a new run."""
    sources = scenario_sources()
    sources.fingerprints.update(group="g1", attempt="f1", commit="f1")    # the card works in its own tree
    token = _card_token(scenario, admin_user)
    sources.bind(token, "att-1")
    card = _card_actor(admin_user, token)
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], card, token={"token_id": token})
    service.record_result(run, PASS, card, token={"token_id": token})
    service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")

    sources.end("att-1")                                  # the card ended: its tree is refused from now on

    for measure in (False, True):                         # the window's display path first
        state = service.case_states(scenario, [manual], measure=measure)[manual["case_id"]]
        assert (state["run_state"], state["rerun_reason"], state["review_result"]) == ("done", None, "pass")
        assert state["review"]["verdict"] == "pass" and state["basis_state"] == "valid"

    sources.fingerprints.update(commit="f2", group="g2")  # what it left and the Group are other sources now
    for measure in (False, True):
        state = service.case_states(scenario, [manual], measure=measure)[manual["case_id"]]
        assert (state["run_state"], state["rerun_reason"], state["review_result"]) == ("done", None, "pass")
        assert state["review"]["verdict"] == "pass" and state["basis_state"] == "valid"
    sources.fingerprints.update(commit=None, group=None)  # neither can be measured any more
    state = service.case_states(scenario, [manual], measure=True)[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"], state["review_result"]) == ("done", None, "pass")

    changed = service.update_case(manual, {"expected": "two lists", "expected_definition_version": 1}, by="ai")
    state = service.case_states(scenario, [changed], measure=True)[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"]) == (service.RERUN, service.RERUN_DEFINITION)


@pytest.mark.parametrize("group", ["g1", "f1"])
def test_a_running_card_waits_for_a_new_run_only_when_its_own_source_changed(scenario, admin_user, scenario_sources,
                                                                             group):
    """While the card runs, a run made in its attempt's tree is judged on that tree whatever the Group worktree holds:
    the Group changing alone keeps the run, a change of the card's own tree is a rerun -- whether the Group held
    other bytes (``g1``) or the very bytes of the attempt's tree (``f1``) when the run was made."""
    sources = scenario_sources()
    sources.fingerprints.update(group=group, attempt="f1")  # the card works in its own tree
    sources.card["status"] = "active"
    token = _card_token(scenario, admin_user)
    sources.bind(token, "att-1")
    card = _card_actor(admin_user, token)
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], card, token={"token_id": token})
    service.record_result(run, PASS, card, token={"token_id": token})
    state = service.case_states(scenario, [manual], measure=True)[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"], state["basis_state"]) == ("done", None, "valid")

    sources.fingerprints["group"] = "g2"                 # another card's work reached the Group worktree
    for measure in (True, False):
        state = service.case_states(scenario, [manual], measure=measure)[manual["case_id"]]
        assert (state["run_state"], state["rerun_reason"], state["basis_state"]) == ("done", None, "valid")
    service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")

    sources.fingerprints.update(group=group, attempt="f2")   # the card changed its own source after the run
    state = service.case_states(scenario, [manual], measure=True)[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"], state["basis_state"], state["review_result"]) == (
        service.RERUN, service.RERUN_SOURCE, "stale", service.REVIEW_WAITING)


@pytest.mark.parametrize("left", ["the same source", "another source"])
def test_the_window_shows_an_ended_card_as_recorded_whatever_the_commit_it_left(scenario, admin_user,
                                                                               scenario_repo_sources, left):
    """On real repositories, with the card attempt's tree checked out of the Group worktree so both held the same
    bytes when the run was recorded, and nothing remembered of the commit the attempt left: the scenario window
    (``scenario_view``, a display path) and its approval's ``changed_since`` show the recorded run and review at the
    first look after the card ended and again after a restart, whether that commit is the source the run was made on
    or another one; the Group worktree moving on changes nothing either."""
    sources = scenario_repo_sources()
    tree = sources.attempt("att-1")
    token = _card_token(scenario, admin_user)
    sources.bind(token, "att-1")
    card = _card_actor(admin_user, token)
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], card, token={"token_id": token})
    done = service.record_result(run, PASS, card, token={"token_id": token})
    assert done["basis_id"] == done["basis_detail"]["binding"]["group_case_basis_id"]
    service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")
    service.record_approval(scenario_store.get_scenario(scenario["scenario_id"]), approval_kind="review_pass",
                            approved_by=admin_user["user_id"])
    if left == "another source":
        (tree / "server" / "app" / "main.py").write_text("print('b')\n", encoding="utf-8")
    sources.git(tree, "commit", "-q", "--allow-empty", "-am", "the card's result")
    commit = source_fingerprint.CommitTree(repo=sources.group, commit=sources.git(tree, "rev-parse", "HEAD"),
                                           tmp_root=tree.parent / "flow-tmp")
    sources.end("att-1", commit.commit)                   # the card ended: its tree is refused from now on
    assert source_fingerprint.commit_memo(commit) is None

    def look():
        view = service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))
        return view["cases"][0]["current"], view["approval"]["changed_since"]

    first = look()
    source_fingerprint.forget()                           # a restart: nothing is remembered
    source_fingerprint.measure(sources.group)             # the Group measured again by a decision path elsewhere
    second = look()
    (sources.group / "server" / "app" / "main.py").write_text("print('g')\n", encoding="utf-8")   # the Group moved on
    source_fingerprint.measure(sources.group)
    for current, changed_since in (first, second, look()):
        state = (current["run_state"], current["rerun_reason"], current["review_result"], current["basis_state"])
        assert state == ("done", None, "pass", "valid") and changed_since == []
    assert source_fingerprint.commit_memo(commit) is None   # the commit it left was never measured for it
