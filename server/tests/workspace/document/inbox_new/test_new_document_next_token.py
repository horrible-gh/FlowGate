"""A registration inside a continuous run: the next step's token and what the answer says when the run stops."""
from testkit import seed
from testkit.fakes.document_new import doubles, registration, stored  # noqa: F401  (registers the fixtures)

NEXT = {"next_token", "next_token_id", "next_mention", "next_expires_at"}
STOPPED = {"continuation_stop_code", "continuation_stop_reason", "continuation_resumable"}


def continuation(answer: dict) -> dict:
    return {name: value for name, value in answer.items() if name.startswith(("continuation", "next_"))}


def assert_stopped(answer: dict, code: str, words: str) -> None:
    """The run stopped with ``code``: no token is handed out and the message tells the worker to end."""
    assert answer["continuation_stop_code"] == code, answer
    assert STOPPED <= set(answer) and not NEXT & set(answer)
    assert answer["message"].startswith(f"{answer['doc_id']} registered") and words in answer["message"]


def review_of(answer: dict) -> str:
    return stored(answer["doc_id"])["doc_review_status"]


def test_ordinary_token_gets_no_next_step(registration):
    registration.plan("N", "NR", "T", "TR", filled=1)

    answer = registration.register("NR")

    assert continuation(answer) == {}
    assert answer["message"].endswith("registered. You may end the session.")
    assert review_of(answer) == "pending_review"


def test_finished_step_is_approved_and_the_token_of_the_next_step_is_handed_out(registration):
    registration.plan("N", "NR", "T", "TR", filled=1)
    issued = registration.token(continuation_target_seq=4, continuation_instruction_mode="ai_direct")

    answer = registration.register("NR", issued=issued)

    found = continuation(answer)
    assert set(found) == NEXT | {
        "continuation", "continuation_review_mode", "continuation_target_seq", "continuation_instruction_mode",
        "continuation_auto_approve_item_seqs", "continuation_remaining"}
    assert (found["continuation"], found["continuation_review_mode"]) == (True, False)
    assert (found["continuation_target_seq"], found["continuation_remaining"]) == (4, 2)
    assert found["continuation_instruction_mode"] == "ai_direct" and found["continuation_auto_approve_item_seqs"] == []
    assert answer["message"] == (f"{answer['doc_id']} registered. Continuous run: proceed to the next step with "
                                 "next_token/next_mention.")
    assert review_of(answer) == "approved"
    assert registration.slots()[2:] == [None, None]

    row = registration.token_row({"token_id": answer["next_token_id"]})
    assert row["token_id"] != issued["token_id"] and row["consumed_at"] is None
    assert (row["action_scope"], row["doc_ref"], row["group_id"]) == (
        "new", registration.root["doc_id"], registration.group_id)
    assert (row["continuation_target_seq"], row["continuation_locale"]) == (4, "en")
    assert row["issued_to"] == registration.owner["user_id"] and row["ai_run_id"] is None
    assert answer["next_token"] in answer["next_mention"] and answer["next_expires_at"] == row["expires_at"]


def test_run_goes_on_past_the_instruction_the_server_writes_until_its_target(registration):
    registration.plan("N", "NR", "T", "TR", filled=1)

    first = registration.register("NR", issued=registration.token(continuation_target_seq=3))
    instruction, report = registration.slots()[2:]
    last = registration.register("TR", issued={"raw_token": first["next_token"]})

    assert (first["continuation_instruction_mode"], first["continuation_remaining"]) == ("auto_approved", 1)
    assert first["continuation_target_seq"] == 4, "a target on the instruction means its report"
    row = stored(instruction)
    assert (row["type_code"], row["doc_review_status"], report) == ("T", "approved", None)
    assert_stopped(last, "chain_completed", "COMPLETE")
    assert last["continuation_done"] is True and last["continuation_remaining"] == 0
    assert "continuation_paused" not in last
    assert registration.slots()[3] == last["doc_id"] and review_of(last) == "approved"


def test_review_mode_holds_the_run_without_approving(registration):
    registration.plan("N", "NR", "T", "TR", filled=1)
    issued = registration.token(continuation_target_seq=4, continuation_review_mode=True)

    answer = registration.register("NR", issued=issued)

    assert_stopped(answer, "review_hold", "waits for the human go")
    assert answer["continuation_paused"] is True and answer["continuation_review_mode"] is True
    assert review_of(answer) == "pending_review"


def test_document_outside_the_steps_stops_the_run_without_approving(registration):
    answer = registration.register("NR", issued=registration.token(continuation_target_seq=4))

    assert_stopped(answer, "head_slot_mismatch", "A human must triage")
    assert answer["continuation_paused"] is True and "did not fill" in answer["continuation_reason"]
    assert review_of(answer) == "pending_review"


def test_step_that_only_the_server_writes_blocks_the_run_after_the_approval(registration):
    registration.plan("N", "NR", "TSR", filled=1)

    answer = registration.register("NR", issued=registration.token(continuation_target_seq=3))

    assert_stopped(answer, "advance_blocked", "A human must triage")
    assert answer["continuation_reason"].startswith("advance blocked: server_assembled_head:TSR")
    assert review_of(answer) == "approved"


def test_worker_without_the_approval_right_stops_the_run(registration):
    registration.plan("N", "NR", "T", "TR", filled=1)
    project_id = registration.flow["project_id"]
    worker = seed.users.create_user(project_roles=[{"project_id": project_id, "role_id": "role_worker"}])
    issued = registration.token(continuation_target_seq=4, issued_to=worker["user_id"])

    answer = registration.register("NR", issued=issued)

    assert_stopped(answer, "approve_denied", "A human must triage")
    assert review_of(answer) == "pending_review"


def test_engine_run_takes_the_next_step_over_instead_of_a_token(registration, doubles):
    registration.plan("N", "NR", "T", "TR", filled=1)
    issued = registration.token(continuation_target_seq=4, continuation_instruction_mode="ai_direct")
    asked = doubles.engine_run()

    answer = registration.register("NR", issued=issued)

    assert_stopped(answer, "hop_handoff", "fresh worker")
    assert answer["continuation_pending"] is True and answer["continuation_respawn"] is True
    assert (answer["continuation_completed_item_seq"], len(asked)) == (2, 1)
    assert (asked[0]["doc_ref"], asked[0]["target_seq"]) == (registration.root["doc_id"], 4)


def test_failing_next_step_never_undoes_the_registration(registration, doubles):
    for error, code in ((ValueError("no step"), "advance_blocked"), (RuntimeError("broken"), None)):
        own = registration.beside()
        own.plan("N", "NR", "T", "TR", filled=1)
        issued = own.token(continuation_target_seq=4)
        with doubles.for_one_case():
            doubles.fail("next_step", error)
            answer = own.register("NR", issued=issued)

        assert answer.get("continuation_stop_code") == code
        assert (continuation(answer) == {}) is (code is None)
        if code is None:
            assert set(answer) == {"ok", "doc_id", "stored_path", "message", "change_summary"}
            assert answer["message"] == f"{answer['doc_id']} registered. You may end the session."
        assert own.slots()[1] == answer["doc_id"] and own.token_row(issued)["consumed_at"]
        assert review_of(answer) == "approved"
