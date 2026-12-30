"""What keeps the start card of a confirmed Flow from changing kind: ``root_conversion_guard.blocking_code`` in each
state of the Flow, and in the states that only rest. The states are written as the services store them."""
import pytest

from flowgate.ai.invoke import spec_run_meta
from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.delivery.gate.jobs import store as jobs
from flowgate.flow.card.settings import ts_code_first
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.run import apply as run_apply
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.flow.graph.run.root_conversion_guard import blocking_code
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.time_machine import journal
from flowgate.workspace.question.repository import question_loop_waits
from testkit import seed
from testkit.seed import (
    ai_invoke, card_commands, delivery_gate, delivery_verify, flow_card, flow_card_review, flow_graph, judged_review,
)
from testkit.seed import flow_graph_release as states


@pytest.fixture
def resting(flow, admin_user):
    """``root -> card a -> card b`` whose run rests with the root and ``a`` done and ``b`` not started.
    Returns ``{"flow_id", "root", "run_id", "a", "b"}`` (``root`` the requirement's doc id)."""
    root = seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    keys = flow_graph.linear(flow, admin_user, 2)["keys"]
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [keys["r"], keys["a"]])
    return {"flow_id": flow["group_id"], "root": root["doc_id"], "run_id": run_id, "a": keys["a"], "b": keys["b"]}


def code_of(line):
    return blocking_code(line["flow_id"], line["root"])


def reviewed(flow, user, line):
    """A review loop at work on the result of card ``b``; returns the result's doc id."""
    states.started(line["run_id"], line["b"], "review")
    card = {"run_id": line["run_id"], "node_key": line["b"]}
    doc_id = flow_card_review.reviewed_document(flow, user, card, "result_review")
    flow_card_review.judged_by_node(card, "result_review", doc_id)
    judged_review.loop_of(flow, doc_id, rounds=2)
    return doc_id


# ── nothing goes on ──────────────────────────────────────────────────────────

def test_a_flow_resting_with_some_cards_done_is_free(resting):
    assert code_of(resting) is None


def test_a_confirmed_flow_that_never_ran_is_free(flow, admin_user):
    root = seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    flow_graph.linear(flow, admin_user, 1)

    assert blocking_code(flow["group_id"], root["doc_id"]) is None


def test_a_paused_flow_is_free(resting):
    states.held(resting["run_id"], "paused")

    assert code_of(resting) is None


def test_a_card_left_started_with_nothing_working_on_it_is_free(resting):
    states.started(resting["run_id"], resting["b"])

    assert code_of(resting) is None


def test_the_answer_is_the_same_inside_the_flow_guard(resting):
    assert with_flow_guard(resting["flow_id"], lambda: code_of(resting)) is None


def test_the_group_lease_of_an_editing_chat_is_left_to_the_caller(resting, flow, admin_user):
    ai_invoke.hold_lease(flow, admin_user)

    assert code_of(resting) is None


def test_marks_past_their_time_count_for_nothing_and_are_left_as_they_are(resting, overdue_marks):
    marks = overdue_marks(resting["flow_id"], resting["run_id"], resting["b"])
    before = marks()

    assert code_of(resting) is None
    assert marks() == before


# ── a test run ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("state, code", [
    ("running", "flow_test_running"), ("picked", "flow_test_running"), ("cancelling", "flow_test_running"),
    ("cancelled", None), ("passed", None), ("failed", None),
])
def test_a_test_run_of_the_flow(resting, flow, admin_user, state, code):
    delivery_verify.make_run(delivery_verify.create_ts(flow, admin_user), state)

    assert code_of(resting) == code


def test_a_code_run_a_test_card_waits_for(resting, code_runs_expected):
    bound = {"run_id": resting["run_id"], "node_key": resting["b"], "attempt_id": "att_1"}

    ts_code_first.expect(bound)
    assert code_of(resting) == "flow_test_running"
    ts_code_first.expected_done(bound)
    assert code_of(resting) is None


def test_a_code_run_is_found_by_its_binding_to_the_run(resting, project, admin_user):
    elsewhere = seed.flows.create_flow(project)     # no test run of this Flow's documents: only the binding tells it
    run = delivery_verify.make_run(delivery_verify.create_ts(elsewhere, admin_user))
    assert code_of(resting) is None

    spec_run_meta.merge_run_meta(run["run_id"], graph_code_run={"run_id": resting["run_id"], "node_key": resting["b"]})

    assert code_of(resting) == "flow_test_running"


def test_code_runs_that_cannot_be_read_count_as_running(resting, unreadable_code_runs):
    assert code_of(resting) == "flow_test_running"


# ── a merge ──────────────────────────────────────────────────────────────────

def test_a_result_being_merged(resting):
    states.merging(states.started(resting["run_id"], resting["b"], "review"))

    assert code_of(resting) == "flow_merging"


@pytest.mark.parametrize("kind", ["gate_publish", "gate_cleanup"])
def test_a_gate_job_not_ended(resting, flow, kind):
    request = {"group_id": flow["group_id"], "run_id": resting["run_id"], "decision_id": "gd_1", "cleanup_nonce": "n_1"}
    created = jobs.create_or_get_job(kind, flow["project_id"], request, group_id=flow["group_id"], wake=False)
    assert created.ok, created

    assert code_of(resting) == "flow_merging"


def test_an_open_merge_conflict(resting, flow):
    delivery_gate.merge_session(flow)

    assert code_of(resting) == "flow_merging"


def test_a_time_machine_not_finished(resting, flow, admin_user):
    def start():
        ctx = run_apply.load_context(run_store.run_by_id(resting["run_id"]), flow["project_id"], admin_user["user_id"])
        journal.emit(ctx, journal.new_operation_id(), journal.STARTED, node_key=resting["a"],
                     plan={"node_key": resting["a"]})

    with_flow_guard(resting["flow_id"], start)

    assert code_of(resting) == "flow_merging"


# ── an AI at work ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", ["running", "stopping"])
def test_a_run_at_work(resting, status):
    states.held(resting["run_id"], status)

    assert code_of(resting) == "flow_ai_running"


def test_an_ai_execution_asked_for(resting):
    attempt_id = states.started(resting["run_id"], resting["b"])
    ledger.request(attempt_id, resting["run_id"], "write", {"node_key": resting["b"]})

    assert code_of(resting) == "flow_ai_running"


def test_a_card_ai_that_holds_no_group_lease(resting, flow):
    states.started(resting["run_id"], resting["b"])
    states.held(resting["run_id"], "running")
    flow_graph.running_execution(resting["run_id"], resting["b"])
    states.held(resting["run_id"], "paused")            # the pause alone does not count: the card's AI does

    assert group_ai_leases.get_active(flow["group_id"]) is None
    assert code_of(resting) == "flow_ai_running"


def test_a_review_loop_at_work(resting, flow, admin_user):
    reviewed(flow, admin_user, resting)

    assert code_of(resting) == "flow_ai_running"


def test_a_hand_off_to_the_next_stage(resting):
    ledger.begin_handoff("gx_handed", resting["run_id"])
    try:
        assert code_of(resting) == "flow_ai_running"
    finally:
        ledger.end_handoff("gx_handed")
    assert code_of(resting) is None


@pytest.mark.parametrize("by_run", [True, False])
def test_the_commands_of_a_card(resting, flow, by_run):
    card_commands.left_running(flow, resting["b"], graph_run_id=resting["run_id"] if by_run else None)

    assert code_of(resting) == "flow_ai_running"


# ── a question ───────────────────────────────────────────────────────────────

def test_a_question_on_the_root_document(resting, admin_user):
    flow_card.question(resting["root"], admin_user)

    assert code_of(resting) == "flow_question_open"


def test_a_question_on_another_document_is_free(resting, flow, admin_user):
    other = seed.documents.create_document(flow, admin_user)
    flow_card.question(other["doc_id"], admin_user)

    assert code_of(resting) is None


def test_a_review_loop_parked_for_its_questions(resting, flow, admin_user):
    doc_id = reviewed(flow, admin_user, resting)
    question_loop_waits.insert({
        "group_id": flow["group_id"], "doc_ref": doc_id, "loop_run_id": judged_review.AI_RUN, "node_key": resting["b"],
        "asked_hop_kind": "review", "asked_round_no": 1, "resume_stage": "review", "resume_round_no": 1})

    assert code_of(resting) == "flow_question_open"


@pytest.mark.parametrize("on_root, code", [(True, "flow_question_open"), (False, None)])
def test_a_paused_ai_chain(resting, flow, admin_user, on_root, code):
    other = seed.documents.create_document(flow, admin_user)
    document = {**other, "doc_id": resting["root"]} if on_root else other
    ai_invoke.pause_chain(document, admin_user)

    assert code_of(resting) == code


# ── several at once ──────────────────────────────────────────────────────────

def test_the_first_reason_from_the_top_is_told(resting, flow, admin_user):
    told = []
    flow_card.question(resting["root"], admin_user)
    told.append(code_of(resting))
    states.held(resting["run_id"], "running")
    told.append(code_of(resting))
    delivery_gate.merge_session(flow)
    told.append(code_of(resting))
    delivery_verify.make_run(delivery_verify.create_ts(flow, admin_user))
    told.append(code_of(resting))

    assert told == ["flow_question_open", "flow_ai_running", "flow_merging", "flow_test_running"]
