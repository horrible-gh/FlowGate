"""Failures after the checks: what is taken back, what stays spent, and the order of the steps of a registration."""
from pathlib import Path

from testkit.fakes.document_new import (  # noqa: F401  (registers the fixtures)
    MEMO, doubles, questions_of, registration, stored)

STEPS = ["document_row", "workflow_result", "card_result", "token_consumed", "card_title", "screen_event"]


def assert_taken_back(registration, issued: dict, before: dict) -> None:
    """No document, no file, an open step and a token that still works; only the reserved number is gone."""
    after = registration.state(issued)
    assert after == {**before, "numbers": [before["numbers"][0] + 1]}
    assert registration.actions("doc_created") == [] and registration.slots()[1] is None


def test_failure_while_storing_takes_the_file_and_the_row_back(registration, doubles):
    registration.plan("N", "NR", filled=1)
    issued = registration.token()
    questions = [{"body": "Fine?"}]
    cases = [(None, questions + [{"body": " "}], 400, "question body must not be empty"),
             ("questions", questions, 500, "DB registration error: questions is broken"),
             ("document_row", questions, 500, "DB registration error: document_row is broken")]

    for point, asked, status, message in cases:
        before = registration.state(issued)
        doc_id = registration.next_code("NR")
        with doubles.for_one_case():
            if point:
                doubles.fail(point)
            response = registration.post(issued, registration.body("NR", questions=asked))

        assert (response.status_code, response.json()["error_message"]) == (status, message)
        assert_taken_back(registration, issued, before)
        assert questions_of(doc_id) == []

    doc_id = registration.register("NR", issued=issued, questions=questions)["doc_id"]
    assert doc_id == f"{registration.group_id}.{before['numbers'][0] + 2:04d}-NR"


def test_busy_numbering_is_refused_before_anything_is_written(registration, doubles):
    issued = registration.token()
    before = registration.state(issued)
    doubles.fail("numbering")

    response = registration.post(issued, registration.body())

    assert response.status_code == 503 and "Numbering lock timeout" in response.json()["error_message"]
    assert registration.state(issued) == before


def test_unwritable_folder_is_refused_without_a_document(registration):
    earlier = Path(registration.register("M")["stored_path"])
    folder, kept = earlier.parent, earlier.parent.with_name("kept")
    folder.rename(kept)
    folder.write_text("a file where the folder belongs", encoding="utf-8")
    issued = registration.token()
    before = registration.state(issued)

    response = registration.post(issued, registration.body())

    assert response.status_code == 500 and response.json()["error_message"].startswith("Storage error:")
    after = registration.state(issued)
    assert (after["documents"], after["files"], after["consumed_at"]) == (before["documents"], before["files"], None)


def test_failed_proposal_is_taken_back_with_its_step(registration, doubles, base_checkout):
    content = registration.proposal()
    issued = registration.token()
    cases = [("retired", {}, 410, "tr2_retired"),
             ("store", {}, 500, "TR2 registration failed."),
             ("question", {"questions": [{"body": " "}]}, 400, "question body must not be empty")]

    for failure, fields, status, words in cases:
        before = registration.state(issued)
        with doubles.for_one_case():
            if failure != "retired":
                doubles.proposals_in_use()
            if failure == "store":
                doubles.fail("proposal_store")
            response = registration.post(issued, registration.body("TR2", content=content, **fields))

        assert response.status_code == status and words in response.text, (failure, response.text)
        assert_taken_back(registration, issued, before)
        if failure == "retired":
            assert response.json()["help_url"] == "/flowgate/api/v1/help/items/authoring_guide/TR2"


def test_steps_run_in_order_up_to_the_next_step(registration, doubles):
    registration.plan("N", "NR", "T", "TR", filled=1)
    issued = registration.token(continuation_target_seq=4)
    steps = doubles.order()

    answer = registration.register("NR", issued=issued)

    assert steps == STEPS + ["next_step"]
    assert registration.slots()[1] == answer["doc_id"]


def test_steps_of_a_proposal_run_in_the_same_order(registration, doubles, base_checkout):
    doubles.proposals_in_use()
    content = registration.proposal()
    issued = registration.token()
    steps = doubles.order()

    registration.register("TR2", issued=issued, content=content)

    assert steps == STEPS


def test_failed_workflow_link_keeps_the_document(registration, doubles):
    registration.plan("N", "NR", filled=1)
    issued = registration.token()
    doubles.fail("result_link")

    answer = registration.register("NR", issued=issued)

    assert set(answer) == {"ok", "doc_id", "stored_path", "message", "change_summary"} and answer["ok"] is True
    assert answer["message"] == f"{answer['doc_id']} registered. You may end the session."
    assert registration.slots()[1] is None
    assert stored(answer["doc_id"])["doc_review_status"] == "pending_review"
    assert registration.token_row(issued)["consumed_at"]


def test_card_title_gets_the_raw_title_and_its_failure_changes_nothing(registration, doubles):
    for broken in (False, True):
        calls = doubles.card_titles(broken=broken)
        issued = registration.token()

        answer = registration.register("M", issued=issued, node_title="  Login card ")

        assert calls == [(registration.group_id, answer["doc_id"], issued["token_id"], "  Login card ", "new")]
        assert Path(answer["stored_path"]).read_text(encoding="utf-8") == MEMO


def test_screens_are_told_about_the_new_document(registration, event_sink):
    user_id = registration.owner["user_id"]
    event_sink.subscribe(user_id)

    for doc_type, reviewed in (("N", True), ("M", False)):
        answer = registration.register(doc_type, title="Login")
        doc_id = answer["doc_id"]
        events = [event for event in event_sink.drain() if event.doc_id == doc_id]
        expected = [
            ("file_explorer_refresh", user_id, {"operation": "created", "stored_path": answer["stored_path"]}),
            ("document_explorer_refresh", user_id, {"operation": "created", "doc_id": doc_id, "type": doc_type,
                                                    "title": "Login", "status": "open", "revision_no": 0}),
            ("group_view_refresh", user_id, {"group_id": registration.group_id, "reason": "document_added"})]
        if reviewed:
            expected.append(("doc_review_status_changed", "*", {
                "doc_id": doc_id, "prev_status": None, "next_status": "pending_review", "rejection_reason": None}))

        assert [(event.event_type, event.audience, event.payload) for event in events[:len(expected)]] == expected
        assert {(event.project, event.group_id) for event in events[:len(expected)]} == {
            (registration.flow["project_id"], registration.group_id)}
        assert [event.event_type for event in events].count("doc_review_status_changed") == int(reviewed)
