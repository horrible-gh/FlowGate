"""``ai_role_invocations`` (migration 165): which rows the CHECK rules refuse and which they keep, and the
launch record keys that must stay unique.

Cases are ``(builder, overrides, refused)``: ``i`` is a valid running record, ``e`` a valid finished one. The
checks write into one database per file; a row the database accepts is removed again.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations_ai_roles as roles
from testkit.seed import migrations_probe as probe

T, HEX = roles.T, roles.HEX
CONFIRMED = {"confirmed_model_state": "confirmed", "confirmed_model_values_json": '["m"]'}
REFUSED_ADMISSION = {"result": "admission_refused", "requested_model_state": "not_parsed",
                     "requested_model_value": None, "requested_model_reason": "not_launched"}
QA = {"origin_kind": "card_qa", "purpose": "qa", "target_group_id": "g1", "qa_item_id": "q",
      "qa_card_class": "qa_new", "unit_kind": "qa"}

CASES = [
    # a finished record carries its confirmed-model state
    ("i", {"result": "succeeded", "ended_at": T, "unverifiable_reason": "no_result"}, True),
    ("i", {"result": "succeeded", "ended_at": T}, True),
    # a running record carries nothing of the end
    ("i", {"unverifiable_reason": "x"}, True),
    ("i", {"confirmed_model_values_json": "[]"}, True),
    ("i", {"calls_total": 1}, True),
    ("i", {"confirmed_model_state": "confirmed"}, True),
    # confirmed
    ("e", {**CONFIRMED, "confirmed_coverage": "full"}, True),
    ("e", {**CONFIRMED, "unverifiable_reason": None}, True),
    ("e", {**CONFIRMED, "confirmed_coverage": "full", "unverifiable_reason": None, "confirmed_model_truncated": 1},
     True),
    # unverifiable
    ("e", {"confirmed_model_values_json": '["m"]'}, True),
    ("e", {"confirmed_coverage": "partial"}, True),
    ("e", {"unverifiable_reason": None}, True),
    ("e", {"unverifiable_reason": "  "}, True),
    ("e", {"confirmed_model_truncated": 1}, True),
    # what is kept
    ("i", {}, False),
    ("e", {**CONFIRMED, "confirmed_coverage": "partial", "unverifiable_reason": None,
           "confirmed_model_truncated": 1}, False),
    ("e", {"calls_total": 2, "calls_reported": 1, "calls_absent": 1, "bad_lines": 0}, False),
    # question-and-answer origin and role
    ("e", {**QA, "inv_role": "execution"}, True),
    ("e", {"origin_kind": "card_legacy_attempt", "inv_role": "qa_response", "purpose": "qa", "target_group_id": "g1"},
     True),
    ("e", {**QA, "inv_role": "qa_response"}, False),
    # a launch refused at admission has no run
    ("e", {"ai_run_id": None, "launch_no": None, **REFUSED_ADMISSION, "confirmed_model_state": None,
           "unverifiable_reason": None}, True),
    ("e", {"ai_run_id": None, "launch_no": None, "result": "admission_refused", "requested_model_state": "none",
           "requested_model_value": None, "requested_model_reason": "no_model"}, True),
    ("e", {"ai_run_id": None, "launch_no": None, **REFUSED_ADMISSION}, False),
    ("e", REFUSED_ADMISSION, True),
    ("e", {"ai_run_id": None, "launch_no": None}, True),
    # hashes and sequence
    ("i", {"provider_fingerprint": "Z" * 64}, True),
    ("i", {"provider_fingerprint": HEX.upper()}, True),
    ("i", {"provider_fingerprint": HEX[:63]}, True),
    ("i", {"provider_fingerprint": HEX}, False),
    ("i", {"unit_key_hash": "Z" * 64}, True),
    ("i", {"unit_key_hash": HEX[:63]}, True),
    # one character too many: the CHECK refuses it on SQLite, the 64-character column on PostgreSQL / MySQL
    ("i", {"unit_key_hash": HEX + "a"}, True),
    ("i", {"provider_fingerprint": HEX + "a"}, True),
    ("i", {"create_seq": 0}, True),
    # target, role, requested model, end time and failed model call
    ("i", {"origin_kind": "card_assigned", "inv_role": "execution", "purpose": "write", "target_group_id": "g1"}, True),
    ("i", {"origin_kind": "card_assigned", "inv_role": "execution", "purpose": "write", "target_group_id": "g1",
           "target_attempt_id": "a1", "target_stage": "result", "target_seq": 0, "unit_kind": "assignment"}, False),
    ("i", {"inv_role": "execution"}, True),
    ("i", {"requested_model_reason": "x"}, True),
    ("i", {"requested_model_state": "none", "requested_model_value": None}, True),
    ("i", {"ended_at": T}, True),
    ("e", {"ended_at": None}, True),
    ("e", {"model_call_failure_kind": "http_error", "model_call_no": 2}, True),
    ("e", {"model_http_status": 500}, True),
    ("e", {"model_call_failure_kind": "http_error", "model_call_no": 2, "model_turn_no": 1,
           "model_http_status": 500}, False),
]


@pytest.fixture(scope="module")
def role_db(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("invocation-checks"),
                              latest_sqlite_file) as scratch:
        yield scratch


@pytest.mark.parametrize(("kind", "over", "refused"), CASES, ids=[roles.case_id(*case) for case in CASES])
def test_role_invocation_is_refused_or_kept_by_its_checks(role_db, kind, over, refused):
    row = roles.INVOCATION_BUILDERS[kind](**over)

    assert roles.refuses(role_db, "ai_role_invocations", row) is refused


def test_one_run_cannot_hold_two_records_of_the_same_launch_number(role_db):
    probe.insert_row(role_db, "ai_role_invocations", roles.invocation(inv_id="clash_a#1", ai_run_id="clash_a"))

    with pytest.raises(role_db.rejection):
        probe.insert_row(role_db, "ai_role_invocations", roles.invocation(inv_id="clash_a#1b", ai_run_id="clash_a"))

    assert probe.count_rows(role_db, "ai_role_invocations", ai_run_id="clash_a") == 1


def test_two_records_cannot_share_an_invocation_id(role_db):
    probe.insert_row(role_db, "ai_role_invocations", roles.invocation(inv_id="clash_b#1", ai_run_id="clash_b"))

    with pytest.raises(role_db.rejection):
        probe.insert_row(role_db, "ai_role_invocations", roles.invocation(inv_id="clash_b#1", ai_run_id="clash_c"))

    assert probe.count_rows(role_db, "ai_role_invocations", inv_id="clash_b#1") == 1
