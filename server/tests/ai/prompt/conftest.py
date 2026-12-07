"""Shared setup of the prompt tests: a project with a Flow, a document, a conversation and a chat token.

Builders are called with literal values or real rows; the prompt services read the real test database.
"""
import pytest

from testkit import seed
from testkit.seed import ai_prompt


@pytest.fixture
def project(admin_user, storage_root):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project, title="Billing")


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="N", title="Billing plan", status="open")


@pytest.fixture
def conversation(flow, admin_user):
    """A conversation (CH document) of the Flow."""
    return seed.conversations.create_conversation(flow, admin_user)


@pytest.fixture
def chat_token(conversation, admin_user):
    """A real chat token of the conversation (default read capability)."""
    return seed.tokens.issue_worker_token(conversation, admin_user, action_scope="chat")


@pytest.fixture
def token_rec(flow):
    """The token record fields the document mention builders read."""
    return {"project": flow["project_id"], "group_id": flow["group_id"], "scratch_dir": "scratch"}


@pytest.fixture
def target_doc(document):
    return {key: document.get(key) for key in ("doc_id", "type_code", "seq", "title", "module", "project_id")}


@pytest.fixture
def mention_args(flow, document):
    """The required arguments of ``build_mention`` for a new hand-off of ``document``'s Flow."""
    return dict(
        project=flow["project_id"], module="none", group=flow["group_id"].rsplit(".", 1)[1],
        parent_type="T", parent_doc_number="T0004", parent_title="Approve the plan", parent_doc_id="T0004",
        parent_canonical_doc_id=document["doc_id"], group_id=flow["group_id"], head_type="TR",
        head_status="pending", scratch_dir="", raw_token="tok-mention",
        api_base_url="http://testserver/flowgate/api/v1")


@pytest.fixture
def write_policy():
    """Saves one section of a user's own policy text (``qa``, ``report`` or ``test``)."""
    return ai_prompt.write_policy


@pytest.fixture
def add_review(admin_user):
    """Stores one review of a document revision (by the admin user) and returns the stored row."""
    def add(document, **fields):
        return ai_prompt.add_review(document, admin_user, **fields)

    return add
