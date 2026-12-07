"""Why a card in review waits for a person (``intervention.reasons``): the two kinds, and when the automatic
path or an explicit command may try again."""
import pytest

from flowgate.flow.card.intervention import reasons

SYSTEM_ERRORS = sorted(reasons.SYSTEM_ERROR_REASONS)


@pytest.mark.parametrize("reason", SYSTEM_ERRORS)
def test_automatic_path_failures_are_system_errors(reason):
    assert reasons.kind_of(reason) == reasons.SYSTEM_ERROR
    assert reasons.is_system_error(reason)


@pytest.mark.parametrize("reason", [None, "", "completion_missing", "issuer_lacks_approve",
                                    "review_not_passed:retry_exhausted", "run_not_clean:killed", "something_new"])
def test_every_other_reason_needs_a_person(reason):
    assert reasons.kind_of(reason) == reasons.NEEDS_INTERVENTION


def test_state_names_a_missing_completion_when_nothing_was_recorded():
    assert reasons.state(None) == {"kind": "needs_intervention", "reason": "completion_missing"}
    assert reasons.state("issuer_missing") == {"kind": "system_error", "reason": "issuer_missing"}


@pytest.mark.parametrize("recorded, due", [
    ([], True),
    ([None, ""], True),
    (["issuer_missing"], True),
    (["issuer_missing", "approval_refused"], True),
    (["issuer_missing"] * reasons.SYSTEM_ERROR_RETRY_LIMIT, False),
    (["issuer_missing", "completion_missing"], False),
    (["review_not_passed:retry_exhausted"], False),
])
def test_automatic_retry_is_due_only_for_system_errors_under_the_limit(recorded, due):
    assert reasons.retry_due(recorded) is due


@pytest.mark.parametrize("stop", sorted(reasons.COMMAND_REREQUEST_STOPS))
def test_spent_review_budget_may_be_requested_again_by_a_command(stop):
    reason = reasons.REVIEW_NOT_PASSED + stop

    assert reasons.command_rerequest_due(reason)
    assert reasons.command_reentry_due(reason)
    assert not reasons.retry_due([reason])


@pytest.mark.parametrize("reason", ["review_not_passed:review_verdict_hold", "review_not_passed:restart_orphaned",
                                    "completion_missing", "review_not_started", "review_result_unknown",
                                    "approval_refused", "stage_not_person", "run_not_clean:exit_1"])
def test_command_reenters_holds_and_failed_paths_but_does_not_rerequest_them(reason):
    assert reasons.command_reentry_due(reason)
    assert not reasons.command_rerequest_due(reason)


@pytest.mark.parametrize("reason", [None, 5, "issuer_lacks_approve", "instruction_not_approved", "issuer_missing",
                                    "review_not_passed:stalled", "unknown"])
def test_command_does_not_reenter_permission_or_unknown_reasons(reason):
    assert not reasons.command_reentry_due(reason)


def test_loop_stop_reason_is_read_from_a_not_passed_reason():
    assert reasons.loop_stop_reason("review_not_passed:total_timeout") == "total_timeout"
    assert reasons.loop_stop_reason("review_not_passed:") is None
    assert reasons.loop_stop_reason("run_not_clean:x") is None
    assert reasons.loop_stop_reason(None) is None


@pytest.mark.parametrize("detail, text", [
    ("  model_not_found  ", "model_not_found"),
    ("x" * 600, "x" * reasons.STOP_DETAIL_MAX_CHARS),
    ("   ", None),
    (None, None),
    (12, None),
])
def test_stop_detail_is_trimmed_and_bounded(detail, text):
    assert reasons.stop_detail_text(detail) == text
