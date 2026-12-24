"""Refused registrations: the status and the code of every step, and which refusal comes first when two apply."""
import pytest

from flowgate.ai.source.encoding_probe import PROBE_GLYPH, probe_for
from testkit.fakes.document_new import (  # noqa: F401  (registers the fixtures)
    FAULTS, LONG, MEMO, doubles, registration, stored)

# step: {fault: (status, error code, words of the answer)}
REFUSALS = {
    "request": {
        "missing_field": (400, None, "Required field missing: module"),
        "two_bodies": (400, None, "Exactly one of doc_path or content"),
        "no_body": (400, None, "Exactly one of doc_path or content"),
        "retired_work_plan": (410, "work_plan_retired", "retired"),
        "bad_group_id": (422, None, "Invalid group_id format"),
        "bad_previous_id": (422, None, "Invalid doc_id format"),
    },
    "token": {
        "unbound_token": (403, "forbidden", "context_binding_mismatch"),
        "scenario_of_test_card": (409, "scenario_is_api_only", "login-scenario"),
        "used_result_slot": (409, "result_slot_token_upgrade_required", "reissue_bound_edit_token"),
        "reader": (403, "forbidden", "permission_denied"),
    },
    "references": {
        "unknown_type": (400, None, "Invalid doc_type: ZZ"),
        "missing_previous": (422, None, "does not exist"),
        "group_of_other_project": (422, None, "Group not found"),
        "disposed_group": (409, None, "the group has been disposed"),
        "path_outside_scratch": (422, None, "doc_path is not accessible"),
        "missing_file": (422, None, "doc_path file does not exist"),
    },
    "body": {
        "open_frontmatter": (422, None, "could not be parsed"),
        "foreign_frontmatter": (409, None, "Frontmatter identity mismatch"),
        "failing_frontmatter_check": (500, None, "Internal error while validating the submitted frontmatter"),
        "design_outline": (422, None, "does not match the active D template"),
        "failing_design_template": (503, None, "could not be checked"),
        "scenario_without_case": (400, "invalid_spec", "TS has no test case"),
        "unreadable_proposal": (422, "tr2_spec_invalid", "authoring_guide/TR2"),
        "unpaired_proposal": (409, "tr2_workflow_conflict", "authoring_guide/TR2"),
        "copied_body": (409, None, "Duplicate body"),
        "no_commit_message": (422, "invalid_commit_message", "commit_message is required"),
        "path_outside_repository": (422, None, "../secrets.txt"),
    },
    "turn and text": {
        "server_assembled": (409, None, "TSR is assembled by the server"),
        "out_of_turn": (409, None, "next step is N."),
        "type_of_other_card": (409, None, "next step is DB."),
        "damaged_text": (422, None, "U+FFFD"),
    },
}
EXPECTED = {fault: answer for step in REFUSALS.values() for fault, answer in step.items()}
# Two faults in one request: the first one is answered.
PAIRS = [
    ("missing_field", "unbound_token"),
    ("bad_previous_id", "unbound_token"),
    ("unbound_token", "scenario_of_test_card"),
    ("scenario_of_test_card", "used_result_slot"),
    ("used_result_slot", "reader"),
    ("reader", "unknown_type"),
    ("unknown_type", "missing_previous"),
    ("missing_previous", "group_of_other_project"),
    ("disposed_group", "path_outside_scratch"),
    ("path_outside_scratch", "no_commit_message"),
    ("open_frontmatter", "design_outline"),
    ("open_frontmatter", "no_commit_message"),
    ("design_outline", "copied_body"),
    ("scenario_without_case", "copied_body"),
    ("unreadable_proposal", "copied_body"),
    ("copied_body", "no_commit_message"),
    ("no_commit_message", "path_outside_repository"),
    ("path_outside_repository", "out_of_turn"),
    ("server_assembled", "out_of_turn"),
    ("out_of_turn", "type_of_other_card"),
    ("type_of_other_card", "damaged_text"),
]


def wrong_answers(registration, doubles, cases) -> list[str]:
    """The cases that did not get the refusal of their first fault, with what they got."""
    wrong = []
    for case, own, issued, body in registration.each(doubles, cases):
        response = own.post(issued, body)
        answer = response.json()
        status, code, words = EXPECTED[case[0]]
        found = (response.status_code, (answer.get("error") or {}).get("code") or answer.get("code"))
        if found != (status, code) or words not in response.text:
            wrong.append(f"{' + '.join(case)}: {found} {response.text[:300]}")
    return wrong


def refused(registration, **fields) -> tuple[int, str]:
    response = registration.post(registration.token(), registration.body(**fields))
    return response.status_code, response.text


def test_every_fault_has_an_expected_answer():
    assert set(EXPECTED) == set(FAULTS)


def test_request_with_one_fault_is_refused(registration, doubles, base_checkout):
    assert wrong_answers(registration, doubles, [(fault,) for fault in EXPECTED]) == []


def test_request_with_two_faults_gets_the_earlier_refusal(registration, doubles, base_checkout):
    assert wrong_answers(registration, doubles, PAIRS) == []


def test_missing_fields_are_named_in_a_fixed_order_and_old_field_names_count(registration):
    issued = registration.token()
    body = registration.body()
    named = []

    for name in ["doc_type", "prev_doc_id", "group_name", "module"]:
        body[name] = None
        named.append(registration.post(issued, body).json()["error_message"])

    assert named == [f"Required field missing: {name}" for name in ["doc_type", "prev_doc_id", "group_name", "module"]]
    registration.register("M", issued=issued, group_name=None, group=registration.group_id, prev_doc_id=None,
                          target_id=registration.root["doc_id"])


def test_missing_unknown_and_used_tokens_are_refused_before_the_fields(registration, api_client):
    used = registration.token()
    registration.register("M", issued=used)
    body = registration.body(module=None)

    answers = [api_client(token=raw).post("/api/v1/inbox", json=body) for raw in (None, "unknown", used["raw_token"])]

    assert [answer.status_code for answer in answers] == [401, 401, 401]


@pytest.mark.parametrize("point, doc_type", [("duplicate_lookup", "M"), ("scope_check", "TR")])
def test_duplicate_and_scope_checks_let_the_document_through_when_they_fail(registration, doubles, point, doc_type):
    if point == "scope_check":
        registration.use_git()
    doubles.fail(point)

    meta = stored(registration.register(doc_type, content=LONG)["doc_id"])["meta"]

    assert meta.keys() == ({"content_sha256", "content_sha256_norm"} if point == "scope_check" else set())


def test_long_body_is_refused_in_another_flow_even_when_it_is_reflowed(registration):
    other = registration.beside()
    for content in (LONG, MEMO):
        other.register("M", content=content)
    other.register("M", content=LONG)

    status, text = refused(registration, content=LONG.replace("\n", "\n\n"))
    registration.register("M", content=MEMO)

    assert status == 409 and "Duplicate body" in text


def test_commit_message_is_one_ascii_line_of_at_most_two_hundred_characters(registration):
    messages = ["fix(login): caf\u00e9", "fix(login): one\ntwo", "x" * 201]

    answers = [refused(registration, doc_type="TR", commit_message=message) for message in messages]
    registration.register("TR", commit_message="A sentence, not the recommended form")

    assert [status for status, text in answers if "invalid_commit_message" in text] == [422, 422, 422]


def test_text_that_lost_characters_is_refused_unless_a_reason_is_given(registration):
    foreign = probe_for(registration.token()["token_id"])
    damaged = {"content": "# Login\n\nDamaged \ufffd text.\n", "force_encoding_reason": "quotes a damaged log"}
    cases = [({"body_chars": 1}, "char count expected=1"),
             ({**damaged, "body_chars": 1}, "char count expected=1"),
             ({"content": MEMO + "fg-probe:0000000000-" + PROBE_GLYPH}, "fg-probe"),
             ({"content": MEMO + foreign}, "fg-probe"),
             ({"title": "Login \ufffd"}, "U+FFFD"),
             ({"questions": [{"body": "Damaged \ufffd question"}]}, "U+FFFD"),
             ({"content": "# ???????? ????????\n\n" + "?????? ???????? " * 20 + "\n"}, "The body field")]

    answers = [(fields, *refused(registration, **fields), words) for fields, words in cases]
    registration.register("M", **damaged)

    assert [answer for answer in answers if answer[1] != 422 or answer[3] not in answer[2]] == []


def test_proposal_without_a_project_source_folder_is_refused(registration):
    status, text = refused(registration, doc_type="TR2", content=registration.proposal())

    assert status == 409 and "tr2_source_root_missing" in text


def test_memo_and_chat_are_accepted_out_of_turn(registration, doubles):
    registration.plan("N", "NR")
    doubles.card_writes("DB")

    rows = [stored(registration.register(doc_type)["doc_id"]) for doc_type in ("M", "CH")]

    assert [row["doc_review_status"] for row in rows] == ["approved", "approved"]
    assert registration.slots() == [None, None]
