"""Set up the evidence before the chat worker starts its read-only run."""
import pytest

from testkit.seed import delivery_verify, evidence_requests


@pytest.fixture
def scenario(worktree_flow, admin_user):
    return delivery_verify.create_ts(worktree_flow, admin_user, delivery_verify.SPEC_BODY)


@pytest.fixture
def files(client, scenario):
    def upload(*names):
        return [evidence_requests.upload(client, scenario, name, f"{name}\n".encode()) for name in names]

    return upload


@pytest.fixture
def chat_run(live_chat, worktree_flow, worktree_chat):
    """``chat_run()`` starts a live chat run in reading mode."""
    return lambda: live_chat(worktree_flow, worktree_chat, mode="read_only")
