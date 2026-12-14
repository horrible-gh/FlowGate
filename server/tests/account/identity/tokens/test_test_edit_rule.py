"""The test-path rule of the write turn: what the AI is told about editing test paths when a human asks for a change.

The rule lives in the mention that a merge review's write turn starts its AI run with; it is reached through the public
review-message route, which passes the reviewer's ``allow_test_edits`` choice on. The product is not changed here: the
two notes are compared as they stand.
"""
import pytest

from testkit import seed, wait
from testkit.seed import account_identity as identity_seed

ALLOWED_NOTE = "Test-path edits were allowed for this re-instruction (allow_test_edits=true)"
DENIED_NOTE = "Do not put changes to test paths"
# What the reviewer asks for -> which note the write plan section carries (None: no write plan section at all).
TURNS = [
    pytest.param({"apply_requested": True, "allow_test_edits": True}, ALLOWED_NOTE, DENIED_NOTE, id="apply-with-test-edits"),
    pytest.param({"apply_requested": True, "allow_test_edits": False}, DENIED_NOTE, ALLOWED_NOTE, id="apply-without-test-edits"),
    pytest.param({"apply_requested": True}, DENIED_NOTE, ALLOWED_NOTE, id="apply-and-the-choice-left-out"),
    pytest.param({"apply_requested": False, "allow_test_edits": True}, None, ALLOWED_NOTE, id="question-only-ignores-the-choice"),
]


@pytest.fixture
def review(client, project, flow, git_remote, storage_root):
    return {"path": f"/api/v1/groups/{flow['group_id']}/git/merge/{identity_seed.pending_merge_review(project, flow, git_remote("main"))}/review-message",
            "provider": seed.providers.register_provider()["id"]}


def send(client, review, **turn):
    body = {"message": "Please fix the test", "provider_id": review["provider"], "provider_pinned": True, **turn}
    return client.post(review["path"], headers={"x-locale": "en"}, json=body)


@pytest.mark.parametrize("turn,present,absent", TURNS)
def test_the_write_turn_names_the_test_path_rule_the_reviewer_chose(client, review, ai_executor, turn, present, absent):
    response = send(client, review, **turn)

    assert response.status_code == 200 and response.json()["result"]["status"] == "accepted", response.json()
    prompt = wait.until(lambda: ai_executor.prompts and ai_executor.prompts[0], message="the review run never started")
    assert absent not in prompt
    if present:
        assert present in prompt and "## Write plan submission" in prompt
    else:
        assert "## Write plan submission" not in prompt
