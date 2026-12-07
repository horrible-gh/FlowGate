"""Fixtures shared by the workspace/document tests."""
import pytest

from testkit import seed
from testkit.fakes.workspace_document import ai_running, racing_writer  # noqa: F401  (registers the fixtures)


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Deploy instruction")


@pytest.fixture
def outsider(store):
    return seed.users.create_user()


@pytest.fixture
def save_body(client):
    """Write a document body through the console save route."""

    def save(doc, content):
        response = client.patch(f"/api/v1/documents/{doc['doc_id']}/content", json={"content": content})
        assert response.status_code == 200, response.json()

    return save


@pytest.fixture
def worker_client(api_client, document, admin_user):
    """A client holding the worker edit token of ``document``."""
    return api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])


@pytest.fixture
def writer_client(api_client, document, admin_user):
    """A client whose group-bound token has read_write source access (the ``resolve_base_dirty`` scope)."""
    token = seed.tokens.issue_worker_token(document, admin_user, action_scope="resolve_base_dirty")
    return api_client(token=token["raw_token"])



@pytest.fixture
def attach(client):
    """Upload one file to a document through the console route and return the stored listing."""

    def upload(doc, name="notes.txt", data=b"hello world\n", content_type="text/plain"):
        response = client.post(f"/api/v1/documents/{doc['doc_id']}/attachments",
                               files=[("file", (name, data, content_type))])
        assert response.status_code == 201, response.json()
        return response.json()["data"]

    return upload


@pytest.fixture
def base_checkout(flow):
    """The project's base source checkout as a plain folder: where a copy lands when no Flow is named."""
    from flowgate.infra.storage import paths
    from flowgate.workspace.project.repository import projects

    root = paths.src_root(projects.get_by_id(flow["project_id"])["project_name"], "main")
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def chat_flow(admin_user, git_remote, storage_root):
    """A Flow whose project has a real repository and worktree, with one chat document (``chat``)."""
    from testkit.seed import delivery_gate

    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    delivery_gate.connect_git(project, git_remote("main"))
    delivery_gate.open_worktree(flow)
    return {**flow, "chat": seed.conversations.create_conversation(flow, admin_user)}


@pytest.fixture
def start_run(live_chat, chat_flow):
    """Start a live chat run (reading mode) of ``chat_flow``; needs the ``live_chat`` fixture imported by the test."""
    return lambda: live_chat(chat_flow, chat_flow["chat"], mode="read_only")


@pytest.fixture
def chat_run(start_run):
    return start_run()
