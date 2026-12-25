"""Registering a new document through the inbox: the answer, the stored body, the row and the title per type."""
import hashlib
import json
from pathlib import Path

from flowgate.ai.source.encoding_probe import probe_for
from testkit.fakes.document_new import (  # noqa: F401  (registers the fixtures)
    COMMIT, CONTENT, LONG, MEMO, REPORT, doubles, questions_of, registration, stored)
from testkit.seed import flow_workflow

ANSWER = {"ok", "doc_id", "stored_path", "message", "change_summary"}
# type: (title, review status, meta)
TYPES = {
    "TR": ("Login report", "pending_review", {}),
    "TS": ("Login specification", "pending_review", {"source_access": "read"}),
    "M": ("Login memo", "approved", {}),
    "D": ("Login design", "pending_review", {}),
}


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stored_text(answer: dict) -> str:
    return Path(answer["stored_path"]).read_bytes().decode("utf-8")


def test_document_is_registered_after_its_previous_document(registration):
    for doc_type, (title, review, meta) in TYPES.items():
        content = registration.design() if doc_type == "D" else CONTENT.get(doc_type, MEMO)
        expected_id = registration.next_code(doc_type)
        issued = registration.token()

        answer = registration.register(doc_type, issued=issued, content=content)

        assert set(answer) == ANSWER and answer["ok"] is True
        assert answer["doc_id"] == expected_id
        assert answer["message"] == f"{expected_id} registered. You may end the session."
        assert stored_text(answer) == content
        summary = answer["change_summary"]
        assert (summary["lines_added"], summary["lines_removed"]) == (len(content.splitlines()), 0)
        row = stored(expected_id)
        assert (row["type_code"], row["title"]) == (doc_type, title)
        assert (row["doc_review_status"], row["meta"]) == (review, meta)
        assert (row["triggered_by"], row["owner_id"]) == (registration.root["doc_id"], registration.owner["user_id"])
        assert row["revision_no"] == 0 and answer["stored_path"].endswith(row["file_path"].rpartition("/")[2])
        assert row["commit_message"] == (COMMIT if doc_type == "TR" else None)
        assert registration.token_row(issued)["consumed_at"]
        assert registration.actions("doc_created")[-1] == {"action_code": "doc_created", "doc_id": expected_id}


def test_proposal_takes_its_title_and_meta_from_the_request_or_the_id(registration, doubles, base_checkout):
    doubles.proposals_in_use()
    related = [registration.root["doc_id"]]
    sent = {"title": "Login proposal", "related_doc_ids": related, "force_encoding_reason": "reviewed by hand"}

    for own, fields in ((registration, sent), (registration.beside(), {})):
        doc_id = own.register("TR2", content=own.proposal(), **fields)["doc_id"]

        row = stored(doc_id)
        assert row["title"] == fields.get("title", doc_id)
        assert row["meta"] == {name: value for name, value in fields.items() if name != "title"}


def test_proposal_is_registered_with_its_body_while_proposals_are_in_use(registration, doubles, base_checkout):
    doubles.proposals_in_use()
    content = registration.proposal()

    answer = registration.register("TR2", content=content)

    assert set(answer) == ANSWER | {"doc_type", "revision_no", "body"}
    assert (answer["doc_type"], answer["revision_no"]) == ("TR2", 1)
    assert answer["change_summary"] == {
        "changed": "edit 0, create_file 0, deferred 1; needs_more_work; gate commands 0"}
    assert answer["body"]["edit_spec"] == json.loads(content)["edit_spec"]
    assert answer["stored_path"].endswith("-TR2_document.json")
    assert json.loads(stored_text(answer)) == answer["body"]
    row = stored(answer["doc_id"])
    assert (row["type_code"], row["doc_review_status"], row["revision_no"]) == ("TR2", "pending_review", 1)
    assert registration.slots()[1] == answer["doc_id"]


def test_title_comes_from_the_request_then_the_header_then_the_first_heading_then_the_id(registration):
    header = "---\ntitle: Header title\n---\n# Heading\n"
    sent = [{"title": "Sent title", "content": header}, {"content": header},
            {"content": "---\ntitle: <Title here>\n---\n# Heading\n"},
            {"content": "Text first.\n\n## Section\n\n# Heading\n"}, {"content": "Only a sentence.\n"}]

    rows = [stored(registration.register("M", **fields)["doc_id"]) for fields in sent]

    assert [row["title"] for row in rows] == ["Sent title", "Header title", "Heading", "Heading", rows[4]["doc_id"]]


def test_long_body_keeps_its_fingerprints_and_the_other_facts_in_meta(registration):
    related = [registration.root["doc_id"]]

    doc_id = registration.register("M", content=LONG, related_doc_ids=related,
                                   force_encoding_reason="reviewed by hand")["doc_id"]

    assert stored(doc_id)["meta"] == {
        "related_doc_ids": related, "content_sha256": sha256(LONG),
        "content_sha256_norm": sha256(" ".join(LONG.split())), "force_encoding_reason": "reviewed by hand"}


def test_row_takes_the_module_of_the_flow_the_run_of_the_token_and_a_report_message_with_single_spaces(registration):
    issued = registration.token(ai_run_id="run-seeded")
    report = registration.register("TR", issued=issued, module="other", commit_message="  fix(login):  keep \t it ")
    memo = registration.register("M", commit_message="not ascii \u00e9")

    row = stored(report["doc_id"])
    assert row["module"] == registration.flow["module"] and row["commit_message"] == "fix(login): keep it"
    assert row["origin_ai_run_id"] == "run-seeded" and row["origin_provider_name"] is None
    assert stored(memo["doc_id"])["commit_message"] is None


def test_body_file_of_the_scratch_folder_is_copied_byte_for_byte(registration):
    issued = registration.token()
    source = Path(issued["scratch_dir"]) / "body.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"# Login memo\r\n\r\nWindows lines.\r\n")

    answer = registration.register("M", issued=issued, content=None, doc_path=str(source))

    assert Path(answer["stored_path"]).read_bytes() == source.read_bytes()


def test_questions_sent_along_are_registered_on_the_document(registration):
    answer = registration.register("M", questions=[{"title": "Scope", "body": "Is the logout included?"}])

    assert set(answer) == ANSWER | {"question_precheck"}
    [question] = questions_of(answer["doc_id"])
    assert (question["title"], question["body"], question["asker_kind"]) == (
        "Scope", "Is the logout included?", "ai")


def test_fingerprint_is_of_the_sent_body_or_without_the_probe_but_not_of_the_repaired_body(registration):
    collapsed, repaired = registration.collapsed_header("R0001")
    marks = "\n" + "?" * 60 + "\n"     # text the encoding check refuses unless the probe came through
    clean, kept = LONG + marks + collapsed, LONG + marks + repaired
    refused, answers = [], []

    for name in ("sent", "without the probe"):
        issued = registration.token()
        sent = clean + probe_for(issued["token_id"]) + "\n"
        text = sent if name == "sent" else clean
        refused.append(registration.post(issued, registration.body(content=sent, body_sha256=sha256(kept))))
        answers.append(registration.register("M", issued=issued, content=sent, body_sha256=sha256(text),
                                             body_chars=len(text)))

    assert [response.status_code for response in refused] == [422, 422]
    assert [stored_text(answer) for answer in answers] == [kept, kept]
    line = clean[:clean.index("next_type:")].count("\n") + 1
    assert answers[0]["normalizations"] == answers[1]["normalizations"] == [
        {"kind": "collapsed_next_header", "line_start": line, "inserted_breaks": 6}]
    assert stored(answers[0]["doc_id"])["meta"]["content_sha256"] == sha256(kept)


def test_probe_that_came_through_ends_the_encoding_check_of_the_body(registration):
    issued = registration.token()
    text = "# Login memo\n\n" + "?" * 60 + "\n"

    unproven = registration.post(issued, registration.body(content=text))
    answer = registration.register("M", issued=issued, content=text + probe_for(issued["token_id"]))

    assert unproven.status_code == 422 and "The body field" in unproven.json()["error_message"]
    assert stored_text(answer) == text


def test_report_of_a_git_flow_records_its_scope_and_the_untracked_files(registration):
    registration.use_git()
    flow_workflow.leave_change(registration.worktree, "notes.txt")

    answer = registration.register("TR", content=REPORT.replace("README.md", "notes.txt"))

    assert set(answer) == ANSWER | {"worktree_untracked"}
    scope = stored(answer["doc_id"])["meta"]["tr_scope"]
    assert scope["verdict"] == "pass" and scope["scope_source"] == "group"
    assert scope["reported"] == {"count": 1, "items": ["notes.txt"]}
    assert "notice" not in scope
