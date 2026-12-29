"""The report in a project with a commit message style: its message is taken as it was written, stays what it was
received as, and its approval commits it with all its lines."""
import pytest

from flowgate.delivery.report.commit import commit
from flowgate.shared import commit_style
from testkit import git, seed
from testkit.fakes.document_new import REPORT, doubles, registration, stored  # noqa: F401  (registers the fixtures)
from testkit.seed import commit_styles
from testkit.seed.commit_styles import MESSAGE, SUBJECT


@pytest.fixture
def changed(registration):
    """The registration in a Git Flow whose worktree holds the change the report names."""
    registration.use_git()
    (registration.worktree / "README.md").write_text("changed\n", encoding="utf-8")
    return registration


def approve(registration, doc_id: str) -> tuple[dict, str]:
    """The approval of the report: what it answers and the message of its commit."""
    answer = commit.on_document_approved(doc_id)
    assert answer["committed"] is True, answer
    return answer, git.run(["log", "-1", "--format=%B"], registration.worktree).strip()


@pytest.fixture
def edit(registration, api_client):
    """``edit(doc_id, **fields)``: the AI sends the report again; the response."""
    def send(doc_id: str, **fields):
        document = {**stored(doc_id), "project_id": registration.flow["project_id"], "group_id": registration.group_id}
        token = seed.tokens.issue_worker_token(document, registration.owner, action_scope="edit")["raw_token"]
        return api_client(token=token).post("/api/v1/inbox", json={
            "action": "edit", "project": document["project_id"], "module": document["module"],
            "group_name": registration.group_id, "doc_id": doc_id, "edit_reason": "user_comment",
            "content": REPORT + f"\nEdited with {len(fields)} fields.\n", **fields})

    return send


def test_a_message_in_the_projects_style_is_stored_with_its_lines_and_marked(registration):
    commit_styles.write(registration.flow)

    row = stored(registration.register("TR", commit_message=f"\n{MESSAGE}\n")["doc_id"])

    assert row["commit_message"] == MESSAGE and row["meta"][commit_style.MARK] is True


def test_the_style_is_the_one_of_the_project_whoever_sends_the_report(registration):
    commit_styles.write(registration.flow)
    colleague = registration.token(issued_to=seed.users.create_admin()["user_id"])
    elsewhere = registration.beside(seed.projects.create_project(registration.owner))

    row = stored(registration.register("TR", issued=colleague, commit_message=MESSAGE)["doc_id"])
    refused = elsewhere.post(elsewhere.token(), elsewhere.body("TR", commit_message=MESSAGE,
                                                               content=REPORT + "\nIn another project.\n"))

    assert row["commit_message"] == MESSAGE and row["meta"][commit_style.MARK] is True
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_commit_message", refused.text


def test_its_approval_commits_it_as_written_after_the_project_went_back_to_the_default(changed):
    commit_styles.write(changed.flow)
    doc_id = changed.register("TR", commit_message=MESSAGE)["doc_id"]
    commit_styles.write(changed.flow, mode="default")

    answer, message = approve(changed, doc_id)

    assert message == MESSAGE and answer["subject"] == SUBJECT


def test_a_default_message_is_committed_as_before_after_the_project_got_a_style(changed):
    doc_id = changed.register("TR", commit_message="keep the login")["doc_id"]
    commit_styles.write(changed.flow)

    _answer, message = approve(changed, doc_id)

    assert commit_style.MARK not in stored(doc_id)["meta"]
    assert message.endswith(": keep the login") and "\n" not in message


def test_a_refused_message_is_told_what_is_wrong_and_the_style_not_the_default_format(registration):
    commit_styles.write(registration.flow)
    for message, words in ((" ", "is required"), ("가" * 201, "longer than 200"), ("a\x07", "control character"),
                           ("a\n\nb\v", "control character")):
        response = registration.post(registration.token(), registration.body("TR", commit_message=message))

        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_commit_message", response.text
        told = response.json()["error_message"]
        assert words in told and commit_styles.STYLE in told and commit_styles.default_words(told) == []


def test_an_edit_takes_a_new_message_by_the_style_of_now_and_keeps_a_saved_one(registration, edit):
    doc_id = registration.register("TR")["doc_id"]
    commit_styles.write(registration.flow)

    styled = edit(doc_id, commit_message=MESSAGE)
    assert styled.status_code == 200, styled.text
    assert stored(doc_id)["commit_message"] == MESSAGE and stored(doc_id)["meta"][commit_style.MARK] is True

    commit_styles.write(registration.flow, mode="default")
    kept = edit(doc_id)
    assert kept.status_code == 200, kept.text
    assert stored(doc_id)["commit_message"] == MESSAGE and stored(doc_id)["meta"][commit_style.MARK] is True

    refused = edit(doc_id, commit_message=MESSAGE, force_encoding_reason="reviewed")
    plain = edit(doc_id, commit_message="fix(login): keep it", force_encoding_reason="reviewed", title="Login report")
    assert refused.status_code == 422 and "type(scope): summary" in refused.text
    assert plain.status_code == 200, plain.text
    assert stored(doc_id)["commit_message"] == "fix(login): keep it" and commit_style.MARK not in stored(doc_id)["meta"]
