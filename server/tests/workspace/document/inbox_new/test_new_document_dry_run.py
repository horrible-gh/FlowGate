"""Dry-run of a registration: the verdict of the real one, with numbers, files and the token left as they were."""
from pathlib import Path

from testkit.fakes.document_new import (  # noqa: F401  (registers the fixtures)
    FAULTS, LONG, MEMO, REPORT, doubles, registration)
from testkit.seed import flow_workflow

CHECKS = ["auth", "context_binding", "permission", "doc_type", "referential_integrity"]


def verdict(response) -> tuple[int, dict]:
    """Status and answer; the correlation id and the server's time are new for every request."""
    answer = response.json()
    answer.pop("server_ts", None)
    ((answer.get("error") or {}).get("details") or {}).pop("correlation_id", None)
    return response.status_code, answer


def test_refusal_is_the_same_in_a_dry_run_and_changes_nothing(registration, doubles, base_checkout):
    different = []

    for case, own, issued, body in registration.each(doubles, [(fault,) for fault in FAULTS]):
        states = [own.state(issued)]
        answers = []
        for sent in ({**body, "dry_run": True}, body):
            answers.append(verdict(own.post(issued, sent)))
            states.append(own.state(issued))
        counted = int(own.token_row(issued)["dry_run_count"] or 0)
        same = answers[0] == answers[1] and states[0] == states[1] == states[2]
        if not same or answers[0][0] < 400 or counted:
            different.append((case[0], answers, states, counted))

    assert different == []


def test_accepted_dry_run_changes_only_its_counter(registration):
    for doc_type, checks in (("TS", ["frontmatter_identity"]), ("TR", ["frontmatter_identity", "commit_message"])):
        issued = registration.token()
        body = registration.body(doc_type)
        before = registration.state(issued)

        response = registration.post(issued, {**body, "dry_run": True})

        assert response.status_code == 200, response.text
        assert response.json() == {
            "ok": True, "dry_run": True, "dry_run_count": 1, "dry_run_remaining": 4,
            "message": "Dry-run OK. Submitting this payload will register it; this check registered nothing.",
            "would_register": {"action": "new", "doc_id": None, "group_name": registration.group_id,
                               "doc_type": doc_type, "checks_passed": CHECKS + checks}}
        assert registration.state(issued) == before
        assert registration.post(issued, body).status_code == 201


def test_dry_run_names_every_check_that_applied(registration, doubles):
    registration.plan("N", "NR", filled=1)
    doubles.card_writes("NR")
    issued = registration.token()
    source = Path(issued["scratch_dir"]) / "body.md"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text(LONG, encoding="utf-8")

    response = registration.post(issued, registration.body("NR", content=None, doc_path=str(source), dry_run=True))

    assert response.status_code == 200, response.text
    assert response.json()["would_register"]["checks_passed"] == CHECKS + [
        "workflow_head", "node_token_type", "doc_path", "frontmatter_identity", "dup_body"]
    assert source.is_file()


def test_header_repair_that_only_a_short_document_code_gets_is_shown_in_a_dry_run_and_stored(registration):
    planned, kept = [], []
    for target in ("R0001", registration.root["doc_id"]):
        issued = registration.token()
        content = MEMO + registration.collapsed_header(target)[0]
        planned.append(registration.post(issued, registration.body(content=content, dry_run=True))
                       .json()["would_register"])
        answer = registration.register("M", issued=issued, content=content)
        kept.append((Path(answer["stored_path"]).read_bytes().decode("utf-8"), "normalizations" in answer))

    assert kept == [(MEMO + registration.collapsed_header("R0001")[1], True),
                    (MEMO + registration.collapsed_header(registration.root["doc_id"])[0], False)]
    assert planned[0]["checks_passed"] == CHECKS + ["frontmatter_identity", "header_normalized"]
    assert [entry["kind"] for entry in planned[0]["normalizations"]] == ["collapsed_next_header"]
    assert planned[1]["checks_passed"] == CHECKS + ["frontmatter_identity"] and "normalizations" not in planned[1]


def test_dry_run_of_a_git_report_shows_its_scope_and_the_untracked_files(registration):
    registration.use_git()
    flow_workflow.leave_change(registration.worktree, "notes.txt")
    body = registration.body("TR", content=REPORT.replace("README.md", "notes.txt"))
    issued = registration.token()

    planned = registration.post(issued, {**body, "dry_run": True}).json()["would_register"]
    registered = registration.register("TR", issued=issued, content=body["content"])

    assert planned["checks_passed"][-1] == "tr_scope" and planned["tr_scope"]["verdict"] == "pass"
    assert planned["worktree_untracked"] == registered["worktree_untracked"]


def test_scope_refusal_is_recorded_once_per_request_even_in_a_dry_run(registration, doubles):
    issued, body = registration.case(doubles, "path_outside_repository")

    registration.post(issued, {**body, "dry_run": True})
    registration.post(issued, body)

    recorded = registration.actions("tr_scope_rejected")
    assert [entry["dry_run"] for entry in recorded] == [True, False]
    assert {entry["prev_doc_id"] for entry in recorded} == {registration.root["doc_id"]}
    assert {entry["token_id"] for entry in recorded} == {issued["token_id"]}
    assert recorded[0]["out_of_scope"] == ["../secrets.txt"]


def test_dry_run_limit_counts_accepted_dry_runs_and_leaves_the_real_registration_open(registration):
    issued = registration.token()
    body = registration.body()
    before = registration.state(issued)

    counts = [registration.post(issued, {**body, "dry_run": True}).json()["dry_run_count"] for _ in range(5)]
    refused = registration.post(issued, {**body, "dry_run": True})

    assert counts == [1, 2, 3, 4, 5]
    assert refused.status_code == 429
    assert (refused.json()["dry_run_count"], refused.json()["dry_run_remaining"]) == (5, 0)
    assert registration.state(issued) == before
    assert registration.post(issued, body).status_code == 201


def test_dry_run_flag_may_be_text_or_a_number(registration):
    flags = ["true", 1, "false", 0]

    answers = [registration.post(registration.token(), registration.body(dry_run=flag)) for flag in flags]

    assert [answer.status_code for answer in answers] == [200, 200, 201, 201]


def test_dry_run_accepts_a_retired_proposal_and_an_empty_question_that_the_registration_refuses(registration,
                                                                                              base_checkout):
    sent = [registration.body(questions=[{"body": " "}]), registration.body("TR2", content=registration.proposal())]
    answers = []

    for body in sent:
        issued = registration.token()
        answers += [registration.post(issued, {**body, "dry_run": True}), registration.post(issued, body)]

    assert [answer.status_code for answer in answers] == [200, 400, 200, 410]
    assert answers[3].json()["code"] == "tr2_retired"
