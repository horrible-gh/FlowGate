"""Test card scenario window: a source changed since the case was run shows the case as not run at the next look, and its
result and review come back with the source. The source is measured once per change, never while a case runs."""
import pytest

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import git_timeouts, scenario_repo_sources  # noqa: F401 -- fixtures
from testkit.seed import flow_card, tokens

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
PASS = {"state": "done", "outcome": "pass"}
KEPT = ("done", None, "pass", "valid")
CHANGED = (service.RERUN, service.RERUN_SOURCE, service.REVIEW_WAITING, "stale")


@pytest.fixture
def scenario(card_flow, admin_user):  # noqa: F811
    node = flow_card.test_card(card_flow, admin_user)
    row, _made = service.ensure_scenario(card_flow["group_id"], node["node_key"], by=admin_user["user_id"])
    return row


@pytest.fixture
def person(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _passed(scenario, actor, *, label="TC-001", token=None):
    """A case run and passed by ``actor``."""
    case, = service.register_cases(scenario, [{"case_label": label, "title": label, **MANUAL}], by="ai")
    run, = service.start_runs(scenario, [case["case_id"]], actor, token=token)
    service.record_result(run, PASS, actor, token=token)
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")
    return case


def _shown(current):
    return current["run_state"], current["rerun_reason"], current["review_result"], current["basis_state"]


def _look(scenario):
    """The first case as the window reads it."""
    return _shown(service.scenario_view(scenario_store.get_scenario(scenario["scenario_id"]))["cases"][0]["current"])


def _write(root, text):
    (root / "server" / "app" / "main.py").write_text(text, encoding="utf-8")


def test_the_window_shows_a_changed_source_at_once_and_the_result_again_once_it_is_back(
        client, scenario, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    case = _passed(scenario, person)

    def read():
        view = client.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}").json()
        one = client.get(f"/api/v1/test-cases/{case['case_id']}").json()
        return _shown(view["cases"][0]["current"]), _shown(one["current"])

    assert read() == (KEPT, KEPT)
    _write(root, "print('changed')\n")
    assert read() == (CHANGED, CHANGED)
    _write(root, "print('a')\n")
    assert read() == (KEPT, KEPT)


def test_a_restarted_server_measures_the_source_at_the_first_look(scenario, person, scenario_repo_sources):  # noqa: F811
    root = scenario_repo_sources().group
    _passed(scenario, person)
    _write(root, "print('changed')\n")
    source_fingerprint.forget()

    assert _look(scenario) == CHANGED


def test_the_source_is_measured_once_per_change(scenario, person, scenario_repo_sources, git_timeouts):  # noqa: F811
    root = scenario_repo_sources().group
    _passed(scenario, person)
    git_timeouts.clear()                                  # git runs for a measurement only

    assert _look(scenario) == KEPT and git_timeouts == []
    _write(root, "print('changed')\n")
    assert _look(scenario) == CHANGED
    measured = len(git_timeouts)
    assert measured > 0
    assert _look(scenario) == CHANGED and len(git_timeouts) == measured


def test_no_source_is_measured_while_a_case_runs(scenario, person, scenario_repo_sources, git_timeouts):  # noqa: F811
    root = scenario_repo_sources().group
    _passed(scenario, person)
    other, = service.register_cases(scenario, [{"case_label": "TC-002", "title": "TC-002", **MANUAL}], by="ai")
    run, = service.start_runs(scenario, [other["case_id"]], person)
    _write(root, "print('changed')\n")
    git_timeouts.clear()

    assert _look(scenario)[:3] == KEPT[:3] and git_timeouts == []
    service.cancel_run(run)
    assert _look(scenario) == CHANGED


def test_a_card_run_is_shown_on_the_cards_own_tree_and_the_group_is_not_measured(
        scenario, admin_user, scenario_repo_sources):  # noqa: F811
    sources = scenario_repo_sources()
    tree = sources.attempt("att-1")
    token = tokens.issue_worker_token(documents.get_by_id(scenario["anchor_doc_id"]), admin_user,
                                      action_scope="test_run")["token_id"]
    sources.bind(token, "att-1")
    _passed(scenario, {"kind": "ai", "user_id": admin_user["user_id"], "is_admin": True, "name": "AI", "card": True,
                       "ref": token}, token={"token_id": token})

    _write(sources.group, "print('group')\n")
    assert _look(scenario) == KEPT
    _write(tree, "print('card')\n")
    assert _look(scenario) == CHANGED
    assert source_fingerprint.memo_lookup(sources.group) is None


def test_a_source_that_cannot_be_measured_leaves_the_window_as_recorded(
        scenario, person, scenario_repo_sources, tmp_path):  # noqa: F811
    root = scenario_repo_sources().group
    _passed(scenario, person)
    (root / "link").symlink_to(tmp_path)                  # the scan refuses a link

    assert _look(scenario) == ("done", None, "pass", "unchecked")
