"""F166-3: the review assignments the server chains by itself are bounded (``review.assigned.CHAIN_LIMIT``).

A review assignment opened after the stage's previous one (the document read as a new submission) gets the full review
count again. Every path that opens one goes through ``review.assigned.open_review_stage_locked`` — the take-over after a
loop's verdict and the run read's reconciliation (RC-3 result, RC-5 reused instruction) alike — and there, inside the
Flow guard, it is chained by the server itself unless the submission it links is proven a person's save
(``written_by``). In one attempt's review stage those chained assignments are at most ``CHAIN_LIMIT``; at the limit no
next one is opened and ``review_chain_limit`` is recorded once for the submission, its check and write in that guard
(two refusals at once record it once). Below the limit nothing changes. A person's save is not counted, and a person's
explicit step / full command (``run_service._rerequest_reviews``, the command's own call) requests the refused
submission again — also after an earlier submission's pass — and starts the count again. An open instruction card
stopped by the limit tells it as its intervention. Built on stored rows only (``testkit.seed.flow_card_review``).
"""
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from flowgate.ai.roles import assignment_store
from flowgate.flow.card.intervention import reasons
from flowgate.flow.card.settings.review import assigned
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.card.settings.stages import manual
from flowgate.flow.graph.engine.nodes import approval as node_approval
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.infra.db.connection import get_store
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit import wait
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import flow_card_review, flow_workflow

REAL_STAGES = [pytest.param(sa.INSTRUCTION_REVIEW, id="instruction"), pytest.param(sa.RESULT_REVIEW, id="result")]
STAMP = flow_card_review.STAMP


# ── the reason ──

def test_the_limit_is_a_needs_intervention_a_command_reenters():
    assert assigned.REVIEW_CHAIN_LIMIT == reasons.REVIEW_CHAIN_LIMIT
    assert reasons.kind_of(reasons.REVIEW_CHAIN_LIMIT) == reasons.NEEDS_INTERVENTION
    assert not reasons.retry_due([reasons.REVIEW_CHAIN_LIMIT])           # never retried automatically
    assert reasons.command_reentry_due(reasons.REVIEW_CHAIN_LIMIT)       # a person's step / full command moves it
    assert not reasons.command_rerequest_due(reasons.REVIEW_CHAIN_LIMIT)
    assert assigned.CHAIN_LIMIT == 3


# ── stored rows: run, attempt, node run, assignments, run events, revisions ──

@pytest.fixture
def judged(card_flow, admin_user, ai_starts):  # noqa: F811
    """``judged(stage)`` -> ``(run, doc_id)``: a person's T card open in its run, the document ``stage`` judges and its
    review assignment seq 1 (one round) not passed on revision 1."""
    def make(stage):
        run = flow_card_review.person_card_run(card_flow, admin_user)
        doc_id = flow_card_review.reviewed_document(card_flow, admin_user, run, stage)
        flow_card_review.judged_by_node(run, stage, doc_id)
        flow_card_review.spent_review(card_flow, run, stage, doc_id)
        return run, doc_id

    return make


def next_revision(doc_id):
    """A new revision no record names a writer of (not the loop's proven rework, no person's save): a new submission."""
    get_store()._execute("UPDATE documents SET revision_no = revision_no + 1 WHERE doc_id = ?", [doc_id])


def end_latest(flow, run, stage, verdict=sa.NOT_PASSED + "review_count_exhausted"):
    """The stage's latest review assignment ends with ``verdict`` and its loop works no more: the ledger requests its
    opening made are cancelled unacquired (no AI took them)."""
    from flowgate.flow.graph.run.execution import store as ledger

    def body():
        a = sa.current_review_assignment(run["attempt_id"], stage)
        if a["stage_state"] not in (sa.DONE, sa.FAILED):
            assignment_store.update_state(a["attempt_id"], stage, a["seq"], a["stage_state"], sa.DONE, verdict=verdict)
        for row in get_store()._fetch_all("SELECT exec_id FROM graph_attempt_runs WHERE attempt_id = ? "
                                          "AND status = 'requested'", [run["attempt_id"]]) or []:
            ledger.cancel(row["exec_id"], None, expected="requested")

    flow_access.with_flow_guard(flow["group_id"], body)


def open_review(flow, run, stage, doc_id):
    """``open_review_stage_locked`` inside the Flow guard, as ``manual`` calls it (the document read in the guard)."""
    def body():
        run_row = run_steps.run_by_id(run["run_id"])
        node = run_steps.run_node_row(flow["group_id"], run_row, run["node_key"])
        return assigned.open_review_stage_locked(flow["group_id"], run_row, node, run["attempt_id"], stage,
                                                 run_steps.document_row(doc_id), "person", None, assigned.HELD, [])

    return flow_access.with_flow_guard(flow["group_id"], body)


def review_seqs(run, stage):
    return sorted(row["seq"] for row in assignment_store.for_node(run["run_id"], run["node_key"], run["attempt_id"])
                  if row["stage"] == stage)


def recorded(run, stage, doc_id):
    doc = run_steps.document_row(doc_id)
    return assigned.approval_wait_reasons_for(run["run_id"], run["node_key"], run["attempt_id"], sa.mark(doc),
                                              assigned.b1_stage_of(stage))


def rounds(run, stage):
    return assigned.chained_rounds(run["run_id"], run["node_key"], run["attempt_id"], stage)


def chain_up_to_the_limit(flow, run, stage, doc_id, last_verdict=sa.NOT_PASSED + "review_count_exhausted"):
    for n in range(assigned.CHAIN_LIMIT):
        next_revision(doc_id)
        opened = open_review(flow, run, stage, doc_id)
        assert isinstance(opened, dict), opened              # below the limit: opened as before
        assert opened["seq"] == n + 2
        end_latest(flow, run, stage, last_verdict if n == assigned.CHAIN_LIMIT - 1 else
                   sa.NOT_PASSED + "review_count_exhausted")
    assert rounds(run, stage) == assigned.CHAIN_LIMIT


def take_over(flow, run, stage):
    assigned.take_over_submission(flow["group_id"], sa.current_review_assignment(run["attempt_id"], stage),
                                  assigned.HELD, [])


def node_row(run):
    return run_reads.node_run(run["run_id"], run["node_key"])


def reconcile(flow, run):
    """The run read's reconciliation of the node (``reconcile_row``), as the run read calls it."""
    assigned.reconcile_row(flow["group_id"], run_steps.run_by_id(run["run_id"]), node_row(run))


def command(flow, run):
    """A person's step / full command: inside its Flow guard, the command's own call over the run's cards
    (``run_service._rerequest_reviews``, the ``rerequest_review`` hook) on the running run. Returns the node keys it
    requested again; the loops it requests are not started here."""
    get_store()._execute("UPDATE graph_runs SET status = 'running' WHERE run_id = ?", [run["run_id"]])

    def body():
        ctx = run_steps.load_context(run_steps.run_by_id(run["run_id"]))
        return run_service._rerequest_reviews(ctx)

    return flow_access.with_flow_guard(flow["group_id"], body)


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_chained_reviews_stop_at_the_limit_with_one_record(card_flow, judged, stage):
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)

    next_revision(doc_id)
    assert open_review(card_flow, run, stage, doc_id) == assigned.CHAIN_LIMITED
    assert open_review(card_flow, run, stage, doc_id) == assigned.CHAIN_LIMITED
    assert review_seqs(run, stage) == [1, 2, 3, 4]          # no next assignment
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]     # once


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_two_refusals_at_once_record_the_limit_once(card_flow, judged, stage):
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)
    start = threading.Barrier(2)

    def refused(_):
        start.wait(timeout=10)
        return open_review(card_flow, run, stage, doc_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(refused, range(2)))
    assert results == [assigned.CHAIN_LIMITED, assigned.CHAIN_LIMITED]
    assert review_seqs(run, stage) == [1, 2, 3, 4]
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]     # once, not once per call


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_reviews_a_person_save_opens_are_not_counted(card_flow, admin_user, judged, stage):
    run, doc_id = judged(stage)
    for _ in range(assigned.CHAIN_LIMIT):
        flow_card_review.person_save(doc_id, admin_user)
        assert isinstance(open_review(card_flow, run, stage, doc_id), dict)
        end_latest(card_flow, run, stage)
    assert rounds(run, stage) == 0

    next_revision(doc_id)
    assert isinstance(open_review(card_flow, run, stage, doc_id), dict)
    assert rounds(run, stage) == 1


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_a_person_save_at_the_limit_is_reviewed(card_flow, admin_user, judged, stage):
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    flow_card_review.person_save(doc_id, admin_user)

    opened = open_review(card_flow, run, stage, doc_id)
    assert isinstance(opened, dict) and opened["seq"] == assigned.CHAIN_LIMIT + 2
    assert recorded(run, stage, doc_id) == []


# ── the take-over: counted on the submission the guard links ──

def stands_at_the_opening_guard(ident):
    """The thread ``ident`` stands at the entry of the Flow guard the instruction review's take-over opens the next
    assignment in: its innermost frame is ``with_flow_guard`` called by ``manual.proceed_written_instruction_held``,
    called by ``take_over_submission``. By then the take-over has read the document (``needs_new_submission``) and its
    writer (``written_by``, an argument of that call) outside the guard; a guard held elsewhere keeps it there."""
    frame, chain = sys._current_frames().get(ident), []
    while frame is not None and len(chain) < 3:
        chain.append(frame.f_code)
        frame = frame.f_back
    return chain == [flow_access.with_flow_guard.__code__, manual.proceed_written_instruction_held.__code__,
                     assigned.take_over_submission.__code__]


def take_over_with_step_between(flow, run, stage, step):
    """The take-over with ``step`` run after its own reads of the document and of its writer, before the guard that
    opens the next assignment reads it again. The Flow guard is held while the take-over runs; ``step`` runs inside it
    only once the take-over is seen standing at that guard's entry (``stands_at_the_opening_guard``), then the guard
    is let go."""
    held, go, finished = threading.Event(), threading.Event(), threading.Event()
    taker = []

    def hold_the_guard():
        def body():
            held.set()
            assert go.wait(timeout=10)
            step()

        flow_access.with_flow_guard(flow["group_id"], body)

    def take_over_in_turn():
        taker.append(threading.get_ident())
        try:
            take_over(flow, run, stage)
        finally:
            finished.set()

    def reached_or_ended():
        return finished.is_set() or (taker and stands_at_the_opening_guard(taker[0]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        holding = pool.submit(hold_the_guard)
        wait.until(held.is_set, timeout=10, message="the Flow guard was never held")
        taking = pool.submit(take_over_in_turn)
        try:
            wait.until(reached_or_ended, timeout=10,
                       message="the take-over never reached the Flow guard that opens the next assignment")
            if finished.is_set():
                taking.result(timeout=30)
                pytest.fail("the take-over ended before the Flow guard that opens the next assignment")
        finally:
            go.set()
        holding.result(timeout=30)
        taking.result(timeout=30)


def test_the_take_over_at_the_limit_opens_no_next_review(card_flow, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)
    assert run_steps.written_by(doc_id)["author"] != "person"          # no person proven to write it: counted

    take_over(card_flow, run, stage)
    assert review_seqs(run, stage) == [1, 2, 3, 4]          # no next assignment
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]


def test_a_person_save_after_the_take_over_read_is_not_counted(card_flow, admin_user, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)                                   # what the take-over reads: no person proven

    take_over_with_step_between(card_flow, run, stage, lambda: flow_card_review.person_save(doc_id, admin_user))
    latest = sa.current_review_assignment(run["attempt_id"], stage)
    assert (latest["seq"], latest["basis_revision_no"]) == (assigned.CHAIN_LIMIT + 2, 6)    # the person's revision
    assert rounds(run, stage) == assigned.CHAIN_LIMIT       # not counted
    assert recorded(run, stage, doc_id) == []


def test_a_revision_no_person_wrote_after_the_take_over_read_is_counted(card_flow, admin_user, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    flow_card_review.person_save(doc_id, admin_user)        # what the take-over reads: a person's save

    take_over_with_step_between(card_flow, run, stage, lambda: next_revision(doc_id))
    assert review_seqs(run, stage) == [1, 2, 3, 4]          # the linked revision is no person's: refused
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]


# ── the run read's reconciliation ──

def test_the_reconciliation_of_a_reused_instruction_is_bounded_and_tells_it(card_flow, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    get_store()._execute("UPDATE graph_stage_assignments SET reused_doc_id = ? WHERE attempt_id = ? "
                         "AND stage = 'instruction' AND seq = 0", [doc_id, run["attempt_id"]])
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)

    reconcile(card_flow, run)                               # RC-5: the reused instruction's next review
    reconcile(card_flow, run)
    assert review_seqs(run, stage) == [1, 2, 3, 4]
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]

    told = node_approval.intervention(card_flow["group_id"], node_row(run), "document")
    assert told is not None and (told["kind"], told["reason"]) == (reasons.NEEDS_INTERVENTION,
                                                                    reasons.REVIEW_CHAIN_LIMIT)


def written_result(flow, user):
    """``judged(RESULT_REVIEW)`` whose report meets its own gates (``manual.required_result``): the report in review
    is a document with a stored body, and the node holds a written, approved instruction. Returns ``(run, doc_id)``."""
    stage = sa.RESULT_REVIEW
    run = flow_card_review.person_card_run(flow, user)
    doc_id = flow_workflow.filed_document(flow, user, type_code="TR", doc_review_status="pending_review")["doc_id"]
    get_store()._execute("UPDATE documents SET revision_no = 1 WHERE doc_id = ?", [doc_id])
    instruction = flow_workflow.filed_document(flow, user, type_code="T", doc_review_status="approved")
    get_store()._execute("UPDATE graph_node_runs SET instruction_doc_id = ? WHERE run_id = ? AND node_key = ?",
                         [instruction["doc_id"], run["run_id"], run["node_key"]])
    flow_card_review.judged_by_node(run, stage, doc_id)
    flow_card_review.spent_review(flow, run, stage, doc_id)
    return run, doc_id


def test_the_reconciliation_of_a_person_result_is_bounded(card_flow, admin_user, ai_starts):  # noqa: F811
    stage = sa.RESULT_REVIEW
    run, doc_id = written_result(card_flow, admin_user)
    row = {"attempt_id": run["attempt_id"], "stage": sa.RESULT, "seq": 0, "run_id": run["run_id"],
           "group_id": card_flow["group_id"], "node_key": run["node_key"], "role": "execution", "actor": "person",
           "source": "account_default", "decided_at": STAMP, "stage_state": "done"}
    flow_access.with_flow_guard(card_flow["group_id"], lambda: assignment_store.insert_if_absent(row))
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)
    run_row = run_steps.run_by_id(run["run_id"])
    node = run_steps.run_node_row(card_flow["group_id"], run_row, run["node_key"])
    assert manual.required_result(card_flow["group_id"], run["attempt_id"], node, node_row(run),
                                  run_steps.document_row(doc_id)) == manual.OK      # the report's own gates are met

    reconcile(card_flow, run)                               # RC-3: a person's result whose review opening was lost
    reconcile(card_flow, run)
    assert review_seqs(run, stage) == [1, 2, 3, 4]
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]


# ── a person's step / full command ──

def test_a_command_rerequests_the_refused_submission_and_counts_again(card_flow, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id)
    next_revision(doc_id)
    take_over(card_flow, run, stage)
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]

    assert command(card_flow, run) == [run["node_key"]]
    assert review_seqs(run, stage) == [1, 2, 3, 4, 5]
    assert assigned.command_cycle(run["run_id"], run["node_key"], run["attempt_id"], "instruction")[1] == 5
    assert rounds(run, stage) == 0                          # the command starts the count again

    end_latest(card_flow, run, stage)
    next_revision(doc_id)
    take_over(card_flow, run, stage)
    assert review_seqs(run, stage) == [1, 2, 3, 4, 5, 6]
    assert rounds(run, stage) == 1


def test_a_command_rerequests_a_submission_refused_after_a_pass(card_flow, judged):
    stage = sa.INSTRUCTION_REVIEW
    run, doc_id = judged(stage)
    chain_up_to_the_limit(card_flow, run, stage, doc_id, last_verdict=sa.PASSED)
    next_revision(doc_id)                                   # newer than the revision seq 4 passed
    take_over(card_flow, run, stage)
    assert review_seqs(run, stage) == [1, 2, 3, 4]
    assert recorded(run, stage, doc_id) == [reasons.REVIEW_CHAIN_LIMIT]

    assert command(card_flow, run) == [run["node_key"]]
    nxt = sa.current_review_assignment(run["attempt_id"], stage)
    assert (nxt["seq"], nxt["basis_revision_no"]) == (5, 5)  # the refused submission, not the passed one
    assert rounds(run, stage) == 0
