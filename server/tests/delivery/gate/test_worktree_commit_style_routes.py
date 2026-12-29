"""The commit message the AI suggests on the Git screen: the project's style when it has one, the default format
otherwise, and the commit made with it."""
import uuid

import pytest

from testkit import git, seed, wait
from testkit.seed import commit_styles
from testkit.seed.commit_styles import MESSAGE, STYLE, SUBJECT

NOTICE = "[account 2] not logged in (run claude-login2)"
MARKED = "{begin}\n{text}\n{end}\n"
AROUND = {"before": f"{NOTICE}\n{MARKED}", "after": f"{MARKED}\n{NOTICE}\n", "both": f"{NOTICE}\n\n{MARKED}{NOTICE}\n"}
NO_MESSAGE = {"no-marker": f"{NOTICE}\n{{text}}\n", "start-only": "{begin}\n{text}\n", "end-only": "{text}\n{end}\n",
              "wrong-order": "{end}\n{text}\n{begin}\n", "prompt-echoed": "{prompt}\n"}


@pytest.fixture
def worktree(client, worktree_flow):
    """``worktree(action, **body)`` posts to the worktree of a Flow that has one staged change."""
    (worktree_flow["path"] / "shared.txt").write_text("changed\n", encoding="utf-8")

    def post(action, **body):
        return client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/{action}", json=body)

    staged = post("stage", all=True)
    assert staged.status_code == 200, staged.text
    return post


def committed(worktree_flow) -> str:
    return git.run(["log", "-1", "--format=%B"], worktree_flow["path"]).strip()


@pytest.fixture
def run_commit(client, worktree, worktree_flow):
    """``run_commit()`` starts a commit run without a message, waits for its end and returns it."""
    path = f"/api/v1/groups/{worktree_flow['group_id']}/git/execution"

    def run():
        started = client.post(path, json={"scope": "commit", "all": True, "provider_id": "p1",
                                          "request_id": str(uuid.uuid4())})
        assert started.status_code == 200, started.text
        from flowgate.delivery.gate.jobs import runner
        claim = runner.try_claim(started.json()["result"]["execution"]["jobId"])
        if claim is not None:                   # else the server's own runner has it
            runner.execute(claim)

        def execution():
            return client.get(path).json()["result"]["execution"]

        wait.until(lambda: execution()["status"] != "running", timeout=30, message="the run did not end")
        return execution()

    return run


def test_without_a_style_one_line_of_the_default_format_is_asked_for(worktree, commit_answer):
    asked = commit_answer("fix: change\n shared")

    result = worktree("commit-message/suggest", provider_id="p1").json()["result"]

    assert result["suggested"] == "fix: change shared" and "styled" not in result
    assert asked[0]["prompt"].startswith("Write one short English conventional commit subject (type(scope): summary).")
    assert asked[0]["max_tokens"] == 200 and asked[0]["title_output"] is True


@pytest.mark.parametrize("printed", AROUND.values(), ids=AROUND)
@pytest.mark.parametrize("styled, answer", [(False, "fix: change shared"), (True, MESSAGE)], ids=["default", "style"])
def test_what_the_cli_prints_around_the_message_is_not_committed(worktree, worktree_flow, commit_answer, styled, answer,
                                                                 printed):
    if styled:
        commit_styles.write(worktree_flow)
    commit_answer(answer, printed=printed)

    result = worktree("commit-message/suggest", provider_id="p1").json()["result"]
    commit = worktree("commit", message=result["suggested"], styled=result.get("styled", False))

    assert result["suggested"] == answer
    assert commit.status_code == 200 and committed(worktree_flow) == answer, commit.text


@pytest.mark.parametrize("printed", [f"{{begin}}\ndraft\n{{end}}\n{MARKED}", f"{{prompt}}\n{MARKED}"],
                         ids=["two-answers", "after-the-prompt"])
def test_the_last_marked_message_is_the_answer(worktree, commit_answer, printed):
    commit_answer("fix: change shared", printed=printed)

    assert worktree("commit-message/suggest", provider_id="p1").json()["result"]["suggested"] == "fix: change shared"


@pytest.mark.parametrize("printed", NO_MESSAGE.values(), ids=NO_MESSAGE)
@pytest.mark.parametrize("styled", [False, True], ids=["default", "style"])
def test_an_answer_without_both_markers_is_not_suggested(worktree, worktree_flow, commit_answer, styled, printed):
    if styled:
        commit_styles.write(worktree_flow)
    commit_answer("fix: change shared", printed=printed)

    response = worktree("commit-message/suggest", provider_id="p1")

    assert response.status_code == 502 and response.json()["error"]["code"] == "ai_invalid_response", response.text


@pytest.mark.parametrize("answer", [MESSAGE, f"```\n{MESSAGE}\n```\n"], ids=["plain", "in-a-code-block"])
def test_with_a_style_the_suggestion_follows_it_and_is_committed_with_its_lines(
        worktree, worktree_flow, commit_answer, answer):
    commit_styles.write(worktree_flow)
    asked = commit_answer(answer)

    result = worktree("commit-message/suggest", provider_id="p1").json()["result"]
    commit = worktree("commit", message=result["suggested"], styled=result["styled"])

    assert result["suggested"] == MESSAGE and result["styled"] is True
    assert STYLE in asked[0]["prompt"] and commit_styles.default_words(asked[0]["prompt"]) == []
    assert "shared.txt" in asked[0]["prompt"].split("[Staged changes]")[1]
    assert commit.status_code == 200 and commit.json()["result"]["subject"] == SUBJECT, commit.text
    assert committed(worktree_flow) == MESSAGE


def test_the_style_is_the_projects_whoever_asks_for_a_suggestion(worktree, worktree_flow, api_client, admin_user,
                                                                 commit_answer):
    commit_styles.write(seed.projects.create_project(admin_user), style="Another project's style.")
    commit_styles.write(worktree_flow)
    asked = commit_answer(MESSAGE)
    path = f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/commit-message/suggest"

    first = worktree("commit-message/suggest", provider_id="p1")
    second = api_client(seed.users.create_admin()).post(path, json={"provider_id": "p1"})

    assert [answer.json()["result"]["styled"] for answer in (first, second)] == [True, True]
    rules, styles = zip(*(call["prompt"].split("\n\n", 1) for call in asked))
    assert styles[0] == styles[1] and rules[0] != rules[1]      # the markers are new for every request
    assert STYLE in styles[0] and "Another project's style." not in asked[0]["prompt"]


def test_a_message_the_person_types_is_one_line_with_a_style_too(worktree, worktree_flow):
    commit_styles.write(worktree_flow)

    assert worktree("commit", message="first\nsecond").status_code == 200
    assert committed(worktree_flow) == "first second"


@pytest.mark.parametrize("answer, truncated", [(" \n ", False), ("가" * 201, False), (f"{MESSAGE}\v", False), (MESSAGE, True)],
                         ids=["blank", "first-line-too-long", "control-character", "cut-off"])
def test_an_answer_that_is_no_whole_message_is_not_suggested(worktree, worktree_flow, commit_answer, answer, truncated):
    commit_styles.write(worktree_flow)
    commit_answer(answer, truncated=truncated)

    response = worktree("commit-message/suggest", provider_id="p1")

    assert response.status_code == 502 and response.json()["error"]["code"] == "ai_invalid_response", response.text


@pytest.mark.parametrize("printed", [MARKED, AROUND["both"]], ids=["answer-alone", "with-notices"])
def test_a_run_that_asks_the_ai_itself_commits_in_the_style_of_the_project(worktree_flow, run_commit, commit_answer,
                                                                           printed):
    commit_styles.write(worktree_flow)
    commit_answer(MESSAGE, printed=printed)

    assert run_commit()["status"] == "complete"
    assert committed(worktree_flow) == MESSAGE


def test_a_run_whose_answer_has_no_marker_commits_nothing(worktree_flow, run_commit, commit_answer):
    before = git.run(["rev-parse", "HEAD"], worktree_flow["path"])
    commit_answer("fix: change shared", printed=NO_MESSAGE["no-marker"])

    ended = run_commit()

    assert (ended["status"], ended["error"]) == ("stopped", "ai_invalid_response")
    assert git.run(["rev-parse", "HEAD"], worktree_flow["path"]) == before
