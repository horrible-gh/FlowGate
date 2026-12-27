"""Run status transitions (running / paused / idle) through the run service, as the routes call it.

Allowed: start -> running; running -> paused (pause); idle -> paused (pause while an AI answers a card's question);
paused -> running (resume); running | paused -> idle(stopped) (stop of a run with no work in flight);
idle(stopped) -> running (resume, start); idle(needs_intervention) -> running -> idle (resume of a person's wait).
Refused: pause of a paused or stopped run, resume of a running run, stop of a stopped run, a second run while one
is running. Each change is a run status event with its cause. Stop with work in flight (stopping, stop_pending) is in
``test_run_stop.py``; the explicit card retry in ``test_run_retry.py``.
"""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.store import run_store
from flowgate.workspace.document.repository import documents
from testkit import seed
from testkit.fakes import infra_db
from testkit.fakes.flow_graph import run_clock_stands_still  # noqa: F401  (fixture)
from testkit.seed import flow_graph


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


@pytest.fixture
def run(flow, admin_user, line):
    return flow_graph.start(flow, admin_user)


def pause(flow, run, user):
    return run_service.pause_run(flow, run["run_id"], None, user["user_id"])["run"]


def stop(flow, run, user):
    return run_service.stop_run(flow, run["run_id"], None, user["user_id"])


def resume(flow, run, user, mode=None):
    return run_service.resume_run(flow, run["run_id"], None, user["user_id"], mode)["run"]


def status(run):
    row = flow_graph.run_row(run["run_id"])
    return row["status"], row.get("idle_reason")


# ── allowed transitions ──────────────────────────────────────────────────────

def test_start_moves_a_new_run_to_running(run):
    assert status(run) == ("running", None)
    assert flow_graph.run_status_changes(run["run_id"])[0] == (None, "running", "user_start")


def test_pause_moves_running_to_paused_and_keeps_open_cards(flow, run, admin_user, line):
    pause(flow, run, admin_user)

    assert status(run)[0] == "paused"
    assert flow_graph.node_states(run["run_id"])[line["keys"]["a"]] == "open"
    assert flow_graph.run_status_changes(run["run_id"])[-1] == ("running", "paused", "user_pause")


def test_pause_moves_an_idle_run_whose_card_question_an_ai_answers_to_paused(flow, run, admin_user, line):
    execution = flow_graph.running_execution(run["run_id"], line["keys"]["a"])
    flow_graph.end_execution(execution)
    run_service.current_run(flow)
    assert status(run)[0] == "idle", status(run)
    flow_graph.ai_question(line["root_binding"]["doc_id"], admin_user, execution["ai_run_id"])

    pause(flow, run, admin_user)

    assert status(run)[0] == "paused"
    assert flow_graph.run_status_changes(run["run_id"])[-1] == ("idle", "paused", "user_pause")


def test_resume_moves_paused_back_to_running(flow, run, admin_user):
    pause(flow, run, admin_user)

    resume(flow, run, admin_user)

    assert status(run) == ("running", None)
    assert flow_graph.run_status_changes(run["run_id"])[-1] == ("paused", "running", "user_resume")


@pytest.mark.parametrize("paused_first", [False, True])
def test_stop_moves_running_or_paused_to_idle_stopped(flow, run, admin_user, line, paused_first):
    if paused_first:
        pause(flow, run, admin_user)

    stop(flow, run, admin_user)

    assert status(run) == ("idle", "stopped")
    assert flow_graph.node_states(run["run_id"])[line["keys"]["a"]] == "pending"


def test_resume_after_stop_opens_the_stopped_cards_again(flow, run, admin_user, line):
    stop(flow, run, admin_user)

    resumed = resume(flow, run, admin_user, "full")

    assert status(run) == ("running", None)
    assert resumed["open_node_keys"] == [line["keys"]["a"]]


def test_start_on_a_stopped_run_continues_it_instead_of_a_second_run(flow, run, admin_user):
    stop(flow, run, admin_user)

    again = flow_graph.start(flow, admin_user, mode="step")

    assert again["run_id"] == run["run_id"]
    assert status(run) == ("running", None) and again["mode"] == "step"


def test_step_start_records_its_targets(flow, admin_user, line):
    run = flow_graph.start(flow, admin_user, mode="step")

    row = flow_graph.run_row(run["run_id"])
    assert row["run_mode"] == "step"
    assert run["open_node_keys"] == [line["keys"]["a"]]


@pytest.mark.parametrize("mode, targets", [("full", None), ("step", ["a", "b"])])
def test_same_command_right_after_the_resume_finds_the_run_under_mysql_rules(
        store, flow, run, admin_user, run_clock_stands_still, mode, targets):
    run_store.set_run_command(run["run_id"], mode, targets)
    pause(flow, run, admin_user)

    with infra_db.mysql_rules(store):
        while_paused = run_store.set_run_command(run["run_id"], mode, targets)
        resumed = run_store.set_run_status(run["run_id"], "paused", "running")
        recorded = run_store.set_run_command(run["run_id"], mode, targets)

    assert (while_paused, resumed, recorded) == (0, 1, 1)


# ── refused transitions ──────────────────────────────────────────────────────

@pytest.mark.parametrize("prepare, act, code", [
    ("pause", "pause", "run_not_running"),
    ("stop", "pause", "run_not_running"),
    (None, "resume", "run_not_stopped"),
    ("stop", "stop", "run_not_running"),
])
def test_refused_transition_leaves_the_run_as_it_was(flow, run, admin_user, prepare, act, code):
    actions = {"pause": pause, "stop": stop, "resume": resume}
    if prepare:
        actions[prepare](flow, run, admin_user)
    before = status(run), len(flow_graph.run_events(run["run_id"]))

    with pytest.raises(GraphApiError) as refused:
        actions[act](flow, run, admin_user)

    assert (refused.value.status, refused.value.code) == (409, code)
    assert (status(run), len(flow_graph.run_events(run["run_id"]))) == before


def test_one_run_per_flow_while_running(flow, run, admin_user):
    with pytest.raises(GraphApiError) as refused:
        flow_graph.start(flow, admin_user)

    assert refused.value.code == "run_already_active"
    assert len(run_service.list_runs(flow, 10, 0)["items"]) == 1


# ── root binding at the start ────────────────────────────────────────────────

def test_bound_root_document_is_taken_as_done_input_and_opens_the_first_card(flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="R", title="Login requirement")
    graph = flow_graph.linear(flow, admin_user, 2)
    assert graph["root_binding"]["status"] == "bound"

    run = flow_graph.start(flow, admin_user)

    states = flow_graph.node_states(run["run_id"])
    assert states[graph["keys"]["r"]] == "done"
    assert states[graph["keys"]["a"]] == "open" and states[graph["keys"]["b"]] == "pending"
    assert (graph["keys"]["r"], "pending", "done", "root_bound_start") in flow_graph.run_events(run["run_id"])
    assert documents.get_by_id(document["doc_id"]).get("doc_review_status") == document.get("doc_review_status")


def test_isolated_cards_are_left_out_of_the_run(flow, admin_user):
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("x")],
                               [("r", "a")])

    run = flow_graph.start(flow, admin_user)

    assert graph["keys"]["x"] not in flow_graph.node_states(run["run_id"])


# ── what the run waits on ────────────────────────────────────────────────────

def test_start_assigns_the_open_cards_stage_to_its_ai(run, line):
    row = flow_graph.node_row(run["run_id"], line["keys"]["a"])

    assert row["status"] == "open" and row["stage"] in ("instruction", "result")
    assert ("running", "running", "stage_assigned") in flow_graph.run_status_changes(run["run_id"])


def test_card_without_an_ai_leaves_the_run_idle_for_a_person(flow, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    graph = flow_graph.linear(flow, admin_user, 1)

    run = flow_graph.start(flow, admin_user)

    assert status(run) == ("idle", "needs_intervention")
    assert flow_graph.node_states(run["run_id"])[graph["keys"]["a"]] == "open"


def test_resume_of_a_run_waiting_for_a_person_goes_back_to_its_wait(flow, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    flow_graph.linear(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)

    resume(flow, run, admin_user, "full")

    assert status(run) == ("idle", "needs_intervention")
    assert ("idle", "running", "user_resume") in flow_graph.run_status_changes(run["run_id"])
