"""A review assignment's own rework is no new submission (``stages.assignment.needs_new_submission``).

A person's or an unknown author's document reworked by the assignment's own review loop (its rework hop's AI run wrote
the current revision) ends that assignment on its spent review count: the take-over opens no next review assignment
(``review.assigned.take_over_submission``), in the instruction review and the result review alike. A revision a person
saves after that rework is a new submission reviewed again, a write not proven to be the loop's is one too, and an AI
author's document keeps its rule. ``revision_ai_run`` / ``assignment_ai_runs`` read the real records.

The last tests build the case on stored rows only (``testkit.seed.flow_card_review``): the started run, its attempt and
node run, the review assignment rows, the loop's ledger requests and the document revisions. The take-over ends the
spent assignment there, and ``open_review_stage_locked`` (where both take-over steps open a review) opens seq 2 for the
person's save only."""
import pytest

from flowgate.ai.roles import assignment_store
from flowgate.flow.card.settings.review import assigned
from flowgate.flow.card.settings.runtime import flow_access, run_steps
from flowgate.flow.card.settings.stages import assignment as sa
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.fakes.flow_card_review import review_records  # noqa: F401  (fixture)
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import flow_card_review

STAGES = [
    pytest.param(sa.INSTRUCTION_REVIEW, "instruction",
                 {"status": "open", "stage": sa.INSTRUCTION, "instruction_doc_id": "doc-1"}, id="instruction"),
    pytest.param(sa.RESULT_REVIEW, "result", {"status": "review", "result_doc_id": "doc-1"}, id="result"),
]
OTHER_AUTHORS = ["person", "unknown"]


def assignment(stage, author, seq=1):
    """Review assignment ``seq`` of revision 1 (review count 1), its loop stopped with the count spent."""
    return {"attempt_id": "att-1", "run_id": "run-1", "node_key": "n1", "stage": stage, "seq": seq, "author": author,
            "basis_doc_id": "doc-1", "basis_revision_no": 1, "basis_rejection_count": 0,
            "verdict": sa.NOT_PASSED + "review_count_exhausted"}


def reworked(records, stage, row):
    """Review 1 rejected revision 1, the loop's rework hop (``air-rework``) wrote revision 2, no review answered it."""
    records.node("run-1", "n1", row)
    records.loop_runs("att-1", stage, 1, "air-review", "air-rework")
    records.written("doc-1", "air-rework")
    return records.document({"doc_id": "doc-1", "revision_no": 2, "rejection_count": 1,
                             "doc_review_status": "submitted"})


@pytest.mark.parametrize("author", OTHER_AUTHORS)
@pytest.mark.parametrize("stage, kind, row", STAGES)
def test_own_loop_rework_stops_on_the_spent_count(review_records, stage, kind, row, author):
    doc = reworked(review_records, stage, row)
    a = assignment(stage, author)

    assert sa.needs_new_submission(a, doc) is False
    assigned.take_over_submission("flow-1", a, assigned.HELD, [])
    assert review_records.handed == []                      # no review assignment seq 2


@pytest.mark.parametrize("author", OTHER_AUTHORS)
@pytest.mark.parametrize("stage, kind, row", STAGES)
def test_a_person_save_after_the_rework_is_reviewed_again(review_records, stage, kind, row, author):
    reworked(review_records, stage, row)
    review_records.written("doc-1", None)                   # the person's own save
    doc = review_records.document({"doc_id": "doc-1", "revision_no": 3, "rejection_count": 1,
                                   "doc_review_status": "submitted"})
    a = assignment(stage, author)

    assert sa.needs_new_submission(a, doc) is True
    assigned.take_over_submission("flow-1", a, assigned.HELD, [])
    assert review_records.handed == [(kind, "doc-1")]


@pytest.mark.parametrize("stage, kind, row", STAGES)
def test_ai_author_keeps_its_rule(review_records, stage, kind, row):
    reworked(review_records, stage, row)
    review_records.written("doc-1", None)
    doc = review_records.document({"doc_id": "doc-1", "revision_no": 3, "rejection_count": 1,
                                   "doc_review_status": "submitted"})
    a = assignment(stage, sa.AI)

    assert sa.needs_new_submission(a, doc) is False
    assigned.take_over_submission("flow-1", a, assigned.HELD, [])
    assert review_records.handed == []


@pytest.mark.parametrize("stage, kind, row", STAGES)
def test_a_write_of_another_assignments_run_is_a_new_submission(review_records, stage, kind, row):
    reworked(review_records, stage, row)
    review_records.written("doc-1", "air-elsewhere")        # an AI run no request of this assignment ran
    doc = review_records.document({"doc_id": "doc-1", "revision_no": 2, "rejection_count": 1,
                                   "doc_review_status": "submitted"})
    assert sa.needs_new_submission(assignment(stage, "person"), doc) is True
    review_records.written("doc-1", "air-rework")          # seq 1's rework: not seq 2's own
    assert sa.needs_new_submission(assignment(stage, "person", seq=2), doc) is True


def test_the_rework_judgement_reads_only_the_assignments_document(review_records):
    reworked(review_records, sa.RESULT_REVIEW, {"status": "review", "result_doc_id": "doc-2"})
    other = review_records.document({"doc_id": "doc-2", "revision_no": 1, "doc_review_status": "submitted"})
    review_records.written("doc-2", "air-rework")

    assert sa.reworked_by_own_loop(assignment(sa.RESULT_REVIEW, "person"), other) is False
    assert sa.needs_new_submission(assignment(sa.RESULT_REVIEW, "person"), other) is True


def answer(revision_no, ai_run):
    return {"rejection_id": f"rej-{revision_no}", "responded_at": "2026-12-08T10:00:00+09:00",
            "response_revision_no": revision_no, "response_ai_run_id": ai_run}


def test_rework_ledger_names_the_run_that_answered_with_the_current_revision(card_flow, admin_user):
    doc_id = flow_card_review.reworked_document(card_flow, admin_user, revision_no=2,
                                                history=[answer(2, "aiv_rework_one")])
    assert run_steps.written_by(doc_id)["author"] == "unknown"
    assert run_steps.revision_ai_run(doc_id) == "aiv_rework_one"


@pytest.mark.parametrize("history", [
    [answer(2, "aiv_rework_one")],                                    # answered with an earlier revision
    [answer(3, None)],                                                # a person's answer carries no run
    [answer(3, "aiv_rework_one"), answer(3, "aiv_rework_two")],       # two runs: not one writer
    [],
])
def test_rework_ledger_proves_no_run_for_another_revision(card_flow, admin_user, history):
    doc_id = flow_card_review.reworked_document(card_flow, admin_user, revision_no=3, history=history)
    assert run_steps.revision_ai_run(doc_id) is None


def test_real_records_prove_no_rework_when_none_is_recorded(store):
    assert run_steps.revision_ai_run(None) is None
    assert run_steps.revision_ai_run("flowgate.none.0000.0001-TR") is None
    assert run_steps.assignment_ai_runs("att-missing", sa.RESULT_REVIEW, 1) == frozenset()
    assert run_steps.assignment_ai_runs(None, sa.RESULT_REVIEW, 1) == frozenset()


# ── stored rows only: run, attempt, node run, assignments, ledger requests, revisions ──

REAL_STAGES = [pytest.param(sa.INSTRUCTION_REVIEW, id="instruction"), pytest.param(sa.RESULT_REVIEW, id="result")]


@pytest.fixture
def spent(card_flow, admin_user, ai_starts):  # noqa: F811
    """``spent(stage)`` -> ``(run, doc_id, a)``: a person's T card open in its run, the document ``stage``
    judges, its review assignment seq 1 (one round) not passed on revision 1, the loop's review and rework hops in the
    ledger and the rework hop's revision 2 answering the rejection, no review of it."""
    def make(stage):
        run = flow_card_review.person_card_run(card_flow, admin_user)
        doc_id = flow_card_review.reviewed_document(card_flow, admin_user, run, stage)
        flow_card_review.judged_by_node(run, stage, doc_id)
        a = flow_card_review.spent_review(card_flow, run, stage, doc_id)
        flow_card_review.loop_hops(run, stage, "aiv_review_one", "aiv_rework_one")
        flow_card_review.rework_answer(doc_id, "aiv_rework_one")
        return run, doc_id, a

    return make


def review_seqs(run, stage):
    return [row["seq"] for row in assignment_store.for_node(run["run_id"], run["node_key"], run["attempt_id"])
            if row["stage"] == stage]


def open_review(flow, run, stage, doc_id):
    """``open_review_stage_locked`` inside the Flow guard, as ``manual`` calls it for a person's submission."""
    def body():
        run_row = run_steps.run_by_id(run["run_id"])
        node = run_steps.run_node_row(flow["group_id"], run_row, run["node_key"])
        return assigned.open_review_stage_locked(flow["group_id"], run_row, node, run["attempt_id"], stage,
                                                 run_steps.document_row(doc_id), "person", None, assigned.HELD, [])

    opened = flow_access.with_flow_guard(flow["group_id"], body)
    assert isinstance(opened, dict), opened
    return opened


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_stored_rework_ends_the_spent_assignment(card_flow, spent, stage):
    run, doc_id, a = spent(stage)

    assert run_steps.revision_ai_run(doc_id) == "aiv_rework_one"
    assert run_steps.assignment_ai_runs(run["attempt_id"], stage, 1) == {"aiv_review_one", "aiv_rework_one"}
    assert sa.needs_new_submission(a, run_steps.document_row(doc_id)) is False
    assigned.take_over_submission(card_flow["group_id"], a, assigned.HELD, [])
    assert open_review(card_flow, run, stage, doc_id)["seq"] == 1
    assert review_seqs(run, stage) == [1]                   # no review assignment seq 2


@pytest.mark.parametrize("stage", REAL_STAGES)
def test_stored_person_save_after_the_rework_opens_seq_2(card_flow, admin_user, spent, stage):
    run, doc_id, a = spent(stage)
    flow_card_review.person_save(doc_id, admin_user)        # revision 3

    assert run_steps.written_by(doc_id)["author"] == "person"
    assert run_steps.revision_ai_run(doc_id) is None
    assert sa.needs_new_submission(a, run_steps.document_row(doc_id)) is True
    opened = open_review(card_flow, run, stage, doc_id)
    assert (opened["seq"], opened["basis_revision_no"], opened["author"]) == (2, 3, "person")
    assert review_seqs(run, stage) == [1, 2]


def test_stored_person_save_is_taken_over_into_instruction_review_seq_2(card_flow, admin_user, spent):
    run, doc_id, a = spent(sa.INSTRUCTION_REVIEW)
    flow_card_review.person_save(doc_id, admin_user)

    assigned.take_over_submission(card_flow["group_id"], a, assigned.HELD, [])
    assert review_seqs(run, sa.INSTRUCTION_REVIEW) == [1, 2]
