"""Fixtures shared by the workspace/conversation tests."""
import pytest

from testkit import seed
from testkit.fakes.workspace_conversation import audio_lookup_race, edit_worktree, turn_byte_budget  # noqa: F401  (registers the fixtures)
from testkit.fakes.workspace_voice import voice  # noqa: F401  (registers the fixture)


@pytest.fixture(autouse=True)
def own_storage(storage_root):
    """Every test writes conversation files, images and audio into its own storage folder."""
    return storage_root


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def conversation(flow, admin_user):
    """A CH document of ``flow`` owned by the admin."""
    return seed.conversations.create_conversation(flow, admin_user, title="Planning chat")


@pytest.fixture
def plain_document(flow, admin_user):
    """A document of the same Flow that is not a conversation."""
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Deploy instruction")


@pytest.fixture
def member(project):
    """A person with the developer role on the project: may read and change its conversations."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_developer"}])


@pytest.fixture
def viewer(project):
    """A person with the viewer role on the project: may read, may not change."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def outsider(store):
    """A person with no role on the project."""
    return seed.users.create_user()


@pytest.fixture
def chat_token(conversation, admin_user):
    """The chat token an AI worker holds for ``conversation``."""
    from testkit.seed import workspace_conversation

    return workspace_conversation.chat_token(conversation, admin_user)


@pytest.fixture
def worker_client(api_client, chat_token):
    """A client that sends the chat token as its bearer."""
    return api_client(token=chat_token["raw_token"])
