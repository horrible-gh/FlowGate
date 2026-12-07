"""Stage assignment reads and refusals that need no attempt: what an attempt without assignments looks like."""
import pytest

from flowgate.ai.roles import assignment_store
from testkit.seed import ai_roles as roles_seed

LATER = "2026-01-06T10:00:00.000+00:00"


@pytest.fixture
def attempt(flow):
    return roles_seed.stage_attempt(flow)


@pytest.fixture
def insert(flow, guarded):
    """``insert(row)`` runs ``insert_if_absent`` inside the Flow guard transaction the savepoint needs."""
    return lambda row: guarded(flow, lambda: assignment_store.insert_if_absent(row))


def test_store_has_the_assignment_table_and_the_ledger_columns(store):
    assert assignment_store.available() is True
    assert assignment_store.ledger_columns_available() is True


def test_attempt_without_assignments_reads_as_a_pre_feature_attempt(store):
    assert assignment_store.read("attempt-none", "result") is None
    assert assignment_store.latest("attempt-none", "result_review") is None
    assert assignment_store.has_any("attempt-none") is False
    assert assignment_store.for_node("run-none", "node-1", "attempt-none") == []
    assert assignment_store.ledger_exec_for("attempt-none", "result", 0) is None
    assert assignment_store.asked_for_revision("result_review", "doc-none", 1) is False


def test_state_and_intent_of_a_missing_assignment_move_nothing(store):
    assert assignment_store.update_state("attempt-none", "result", 0, "active", "done") is False
    assert assignment_store.set_intent("attempt-none", "result", 0, "execution", "exec-1") is False


def test_row_with_a_column_that_is_not_an_assignment_column_is_refused(store):
    with pytest.raises(ValueError, match="not a stage assignment column"):
        assignment_store.insert_if_absent({"attempt_id": "a", "stage": "result", "seq": 0, "not_a_column": 1})


def test_insert_stores_the_row_and_every_read_finds_it(attempt, insert):
    row = roles_seed.assignment_row(attempt)

    stored, inserted = insert(row)

    assert inserted is True
    assert (stored["attempt_id"], stored["stage"], stored["seq"], stored["role"]) == (
        attempt["attempt_id"], "result", 0, "execution")
    assert (stored["actor"], stored["provider_id"], stored["stage_state"], stored["updated_at"]) == (
        "ai", "prov_first", "active", roles_seed.STAMP)
    assert (stored["fail_cause"], stored["verdict"], stored["intent_kind"], stored["intent_exec_id"]) == (None,) * 4
    assert assignment_store.read(attempt["attempt_id"], "result") == stored
    assert assignment_store.latest(attempt["attempt_id"], "result") == stored
    assert assignment_store.has_any(attempt["attempt_id"]) is True
    assert assignment_store.for_node(attempt["run_id"], attempt["node_key"], attempt["attempt_id"]) == [stored]


def test_insert_of_a_key_that_is_taken_returns_the_row_already_there_and_keeps_it(attempt, insert):
    first, first_inserted = insert(roles_seed.assignment_row(attempt))

    second, second_inserted = insert(roles_seed.assignment_row(attempt, provider_id="prov_second",
                                                                provider_name="Second AI"))

    assert (first_inserted, second_inserted) == (True, False)
    assert second == first and second["provider_id"] == "prov_first"
    assert assignment_store.read(attempt["attempt_id"], "result")["provider_name"] == "First AI"
    assert len(assignment_store.for_node(attempt["run_id"], attempt["node_key"], attempt["attempt_id"])) == 1


def test_review_stage_rows_are_kept_per_submission_and_the_latest_is_the_largest_seq(attempt, insert):
    insert(roles_seed.assignment_row(attempt, stage="result_review", seq=1))
    insert(roles_seed.assignment_row(attempt, stage="result_review", seq=2, provider_id="prov_second"))

    latest = assignment_store.latest(attempt["attempt_id"], "result_review")

    assert (latest["seq"], latest["provider_id"]) == (2, "prov_second")
    assert assignment_store.read(attempt["attempt_id"], "result_review", 1)["provider_id"] == "prov_first"
    assert [row["seq"] for row in assignment_store.for_node(
        attempt["run_id"], attempt["node_key"], attempt["attempt_id"])] == [1, 2]
    assert assignment_store.latest(attempt["attempt_id"], "result") is None


def test_revision_is_asked_for_only_in_the_review_stage_that_holds_its_basis(attempt, insert):
    insert(roles_seed.assignment_row(attempt, stage="result_review"))

    assert assignment_store.asked_for_revision("result_review", "doc-basis", 1) is True
    assert assignment_store.asked_for_revision("result_review", "doc-basis", 2) is False
    assert assignment_store.asked_for_revision("result_review", "doc-other", 1) is False
    assert assignment_store.asked_for_revision("instruction_review", "doc-basis", 1) is False


def test_row_the_table_refuses_is_an_error_and_leaves_nothing_behind(attempt, insert):
    broken = roles_seed.assignment_row(attempt, actor="ai", provider_id=None)

    with pytest.raises(Exception):
        insert(broken)

    assert assignment_store.read(attempt["attempt_id"], "result") is None
    assert assignment_store.has_any(attempt["attempt_id"]) is False


def test_state_moves_only_from_the_expected_state_and_a_finished_stage_stays_put(attempt, insert):
    insert(roles_seed.assignment_row(attempt))
    key = (attempt["attempt_id"], "result", 0)

    wrong_expected = assignment_store.update_state(*key, "waiting", "done", now=LATER)
    unchanged = assignment_store.read(*key)
    moved = assignment_store.update_state(*key, "active", "done", now=LATER)
    done = assignment_store.read(*key)
    again = assignment_store.update_state(*key, "active", "waiting", now="2026-01-07T10:00:00.000+00:00")

    assert wrong_expected is False
    assert (unchanged["stage_state"], unchanged["updated_at"]) == ("active", roles_seed.STAMP)
    assert moved is True
    assert (done["stage_state"], done["updated_at"], done["fail_cause"]) == ("done", LATER, None)
    assert again is False
    assert assignment_store.read(*key) == done


def test_failed_state_carries_its_cause_and_a_review_keeps_its_verdict(attempt, insert):
    insert(roles_seed.assignment_row(attempt))
    insert(roles_seed.assignment_row(attempt, stage="result_review"))

    failed = assignment_store.update_state(attempt["attempt_id"], "result", 0, "active", "failed",
                                           fail_cause="provider_unavailable", now=LATER)
    judged = assignment_store.update_state(attempt["attempt_id"], "result_review", 1, "active", "done",
                                           verdict="approved", now=LATER)

    result = assignment_store.read(attempt["attempt_id"], "result")
    review = assignment_store.read(attempt["attempt_id"], "result_review", 1)
    assert failed is True and (result["stage_state"], result["fail_cause"]) == ("failed", "provider_unavailable")
    assert judged is True and (review["stage_state"], review["verdict"]) == ("done", "approved")
    assert result["provider_id"] == "prov_first" and review["basis_doc_id"] == "doc-basis"


def test_state_move_changes_only_the_assignment_it_names(attempt, insert):
    insert(roles_seed.assignment_row(attempt))
    insert(roles_seed.assignment_row(attempt, stage="result_review"))

    assignment_store.update_state(attempt["attempt_id"], "result", 0, "active", "done", now=LATER)

    assert assignment_store.read(attempt["attempt_id"], "result_review", 1)["stage_state"] == "active"
    assert assignment_store.read(attempt["attempt_id"], "result", 1) is None


def test_intent_is_filled_once_and_the_first_one_stays(attempt, insert):
    insert(roles_seed.assignment_row(attempt))
    key = (attempt["attempt_id"], "result", 0)

    first = assignment_store.set_intent(*key, "execution", "exec-1", now=LATER)
    second = assignment_store.set_intent(*key, "approval", None, now="2026-01-07T10:00:00.000+00:00")

    row = assignment_store.read(*key)
    assert (first, second) == (True, False)
    assert (row["intent_kind"], row["intent_exec_id"], row["updated_at"]) == ("execution", "exec-1", LATER)


def test_approval_intent_has_no_execution_id(attempt, insert):
    insert(roles_seed.assignment_row(attempt, stage="result_review"))

    filled = assignment_store.set_intent(attempt["attempt_id"], "result_review", 1, "approval", now=LATER)

    row = assignment_store.read(attempt["attempt_id"], "result_review", 1)
    assert filled is True and (row["intent_kind"], row["intent_exec_id"]) == ("approval", None)
