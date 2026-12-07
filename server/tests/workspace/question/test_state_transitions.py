"""Transition tables of a question container (none/pending/done) and of an item's responder state.

Item responder states: none -> dispatched -> answered | failed | user_decision. A run claims an item through
the repository's claim (what the AI answer dispatch does); every other move goes through ``q``. After a
server restart ``startup_recover_question_responders`` settles the items whose run was lost.
"""
import pytest
from fastapi import HTTPException

from flowgate.workspace.question import q
from flowgate.workspace.question.repository import question_items
from testkit import questions, seed

RUN = "run-a"
OTHER_RUN = "run-b"
OLD_SERVER_RUN = "aiv_20261205_000001"


@pytest.fixture
def document(admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    return seed.documents.create_document(flow, admin_user, type_code="T")


# ── container ────────────────────────────────────────────────────────────────

def test_first_question_moves_none_to_pending(document, admin_user):
    assert questions.container_status(document) is None

    questions.ask(document, admin_user, "Which bucket keeps the nightly exports?")

    assert questions.container_status(document) == "pending"


def test_answer_to_one_of_two_items_keeps_pending(document, admin_user):
    first, _second = questions.ask(document, admin_user, "Who rotates the API keys?", "How often are keys rotated?")

    assert questions.person_answers(document, admin_user, first)["status"] == "pending"
    assert questions.container_status(document) == "pending"


def test_answer_to_the_last_item_moves_pending_to_done(document, admin_user):
    first, second = questions.ask(document, admin_user, "Which port serves metrics?", "Which path serves health?")
    questions.person_answers(document, admin_user, first)

    assert questions.person_answers(document, admin_user, second)["status"] == "done"
    assert questions.container_status(document) == "done"


def test_new_question_moves_done_back_to_pending(document, admin_user):
    (item_id,) = questions.ask(document, admin_user, "Does the batch run on weekends?")
    questions.person_answers(document, admin_user, item_id)

    questions.ask(document, admin_user, "Does the batch run on holidays?")

    assert questions.container_status(document) == "pending"


def test_second_person_answer_to_a_plain_item_keeps_done(document, admin_user):
    (item_id,) = questions.ask(document, admin_user, "Is the archive compressed with zstd?")
    questions.person_answers(document, admin_user, item_id)

    assert questions.person_answers(document, admin_user, item_id)["status"] == "done"
    assert questions.responder(item_id)["answer_count"] == 2


def test_refused_answer_leaves_the_container_as_it_was(document, admin_user):
    (item_id,) = questions.ask(document, admin_user, "Can the cron move to UTC?")
    assert questions.claim(item_id, RUN)
    questions.responder_answers(document, item_id, RUN)

    with pytest.raises(HTTPException) as refused:
        questions.person_answers(document, admin_user, item_id)

    assert refused.value.status_code == 409
    assert questions.container_status(document) == "done"
    assert questions.responder(item_id)["answer_count"] == 1


# ── item responder state ─────────────────────────────────────────────────────

# Every action takes (document, user, item_id) and tells whether it was accepted.
ACTIONS = {
    "claim_by_another_run": lambda d, u, i: questions.claim(i, OTHER_RUN),
    "responder_answers": lambda d, u, i: bool(questions.responder_answers(d, i, RUN)),
    "person_answers": lambda d, u, i: bool(questions.person_answers(d, u, i)),
    "run_fails": lambda d, u, i: questions.fail(i, "provider_crashed", "exit 1", run_id=RUN),
    "dispatch_refused": lambda d, u, i: questions.fail(i, "no_enabled_provider", "no provider"),
    "responder_escalates": lambda d, u, i: not questions.escalate(d, i, RUN)["already"],
}
SETUP = {
    None: [],
    "dispatched": [lambda d, u, i: questions.claim(i, RUN)],
    "answered": [lambda d, u, i: questions.claim(i, RUN), ACTIONS["responder_answers"]],
    "failed": [lambda d, u, i: questions.claim(i, RUN), ACTIONS["run_fails"]],
    "user_decision": [lambda d, u, i: questions.claim(i, RUN), ACTIONS["responder_escalates"]],
}

# (start, action, end state, accepted)
ALLOWED = [
    (None, "claim_by_another_run", "dispatched", True),
    (None, "dispatch_refused", "failed", True),
    ("dispatched", "responder_answers", "answered", True),
    ("dispatched", "person_answers", "answered", True),
    ("dispatched", "run_fails", "failed", True),
    ("dispatched", "responder_escalates", "user_decision", True),
    ("dispatched", "claim_by_another_run", "dispatched", True),
    ("failed", "claim_by_another_run", "dispatched", True),
    ("failed", "dispatch_refused", "failed", True),
    ("failed", "person_answers", "answered", True),
    ("user_decision", "person_answers", "answered", True),
    ("user_decision", "claim_by_another_run", "dispatched", True),
]
FORBIDDEN = [
    ("dispatched", "dispatch_refused", "dispatched", False),
    ("failed", "run_fails", "failed", False),
    ("answered", "claim_by_another_run", "answered", False),
    ("answered", "run_fails", "answered", False),
    ("answered", "responder_escalates", "answered", False),
    ("answered", "person_answers", "answered", False),
    ("user_decision", "responder_answers", "user_decision", False),
    ("user_decision", "dispatch_refused", "user_decision", False),
    ("user_decision", "responder_escalates", "user_decision", False),
]


def attempt(action, document, user, item_id) -> bool:
    try:
        return bool(action(document, user, item_id))
    except HTTPException as exc:
        assert exc.status_code in (403, 409), exc.detail
        return False


@pytest.mark.parametrize("start, action, end, accepted", ALLOWED + FORBIDDEN, ids=str)
def test_responder_state_transition(document, admin_user, start, action, end, accepted):
    (item_id,) = questions.ask(document, admin_user, "Should refunds above the limit need a second approver?")
    for step in SETUP[start]:
        assert step(document, admin_user, item_id)
    assert (questions.responder(item_id)["responder_state"] or None) == start

    assert attempt(ACTIONS[action], document, admin_user, item_id) is accepted

    assert (questions.responder(item_id)["responder_state"] or None) == end


def test_refused_dispatch_after_a_failure_replaces_the_failure_record(document, admin_user):
    (item_id,) = questions.ask(document, admin_user, "Which currency do refunds use?")
    assert questions.claim(item_id, RUN)
    assert questions.fail(item_id, "provider_crashed", "exit 1", run_id=RUN)

    assert questions.fail(item_id, "no_enabled_provider", "No enabled AI provider.")

    row = questions.responder(item_id)
    assert row["responder_state"] == "failed" and row["responder_run_id"] == RUN
    assert row["responder_error_code"] == "no_enabled_provider"
    assert row["responder_error_message"] == "No enabled AI provider."


# ── recovery after a server restart ──────────────────────────────────────────

def test_restart_settles_the_items_of_lost_responder_runs(document, admin_user):
    lost, answered, old_server = questions.ask(
        document, admin_user, "Who signs the contract?", "Which bank pays out?", "Is the fee refundable?")
    for item_id, run_id in ((lost, RUN), (answered, OTHER_RUN), (old_server, OLD_SERVER_RUN)):
        assert questions.claim(item_id, run_id)
    # The answer landed, then the server stopped before the item left 'dispatched'.
    questions.person_answers(document, admin_user, answered)
    assert question_items.set_responder_state(answered, "dispatched")

    assert q.startup_recover_question_responders() == 2

    lost_row = questions.responder(lost)
    assert lost_row["responder_state"] == "failed" and lost_row["responder_error_code"] == "interrupted"
    assert RUN in lost_row["responder_error_message"]
    assert questions.responder(answered)["responder_state"] == "answered"
    assert questions.responder(old_server)["responder_state"] == "dispatched"
    assert q.startup_recover_question_responders() == 0
