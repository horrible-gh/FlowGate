"""The commit message the AI suggests on the Git screen: the project's style when it has one, the default format
otherwise, and the commit made with it."""
import uuid

import pytest

from testkit import git, seed, wait
from testkit.seed import commit_styles
from testkit.seed.commit_styles import MESSAGE, STYLE, SUBJECT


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


def test_without_a_style_one_line_of_the_default_format_is_asked_for(worktree, commit_answer):
    asked = commit_answer("fix: change\n shared")

    result = worktree("commit-message/suggest", provider_id="p1").json()["result"]

    assert result["suggested"] == "fix: change shared" and "styled" not in result
    assert asked[0]["prompt"].startswith("Write one short English conventional commit subject (type(scope): summary).")
    assert asked[0]["max_tokens"] == 160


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
    assert asked[0]["prompt"] == asked[1]["prompt"]
    assert STYLE in asked[0]["prompt"] and "Another project's style." not in asked[0]["prompt"]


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


def test_a_run_that_asks_the_ai_itself_commits_in_the_style_of_the_project(
        client, worktree, worktree_flow, commit_answer):
    commit_styles.write(worktree_flow)
    commit_answer(MESSAGE)
    path = f"/api/v1/groups/{worktree_flow['group_id']}/git/execution"

    started = client.post(path, json={"scope": "commit", "all": True, "provider_id": "p1", "request_id": str(uuid.uuid4())})
    assert started.status_code == 200, started.text
    from flowgate.delivery.gate.jobs import runner
    claim = runner.try_claim(started.json()["result"]["execution"]["jobId"])
    if claim is not None:                   # else the server's own runner has it
        runner.execute(claim)

    wait.until(lambda: client.get(path).json()["result"]["execution"]["status"] != "running", timeout=30,
               message="the run did not end")
    assert client.get(path).json()["result"]["execution"]["status"] == "complete"
    assert committed(worktree_flow) == MESSAGE
