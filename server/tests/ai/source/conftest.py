"""Shared setup of the remote source tool tests: a project whose source root is a real git repository.

The root lives where the server looks for a project without a Git integration (``src/<name>/branches/main`` in the
storage folder), so ``POST /remote/<operation>`` reaches it through the ordinary fallback routing. Grants and
worker tokens come from the real token service; an operation is always requested over HTTP.
"""
import pytest

from testkit import git, seed
from testkit.seed import ai_source as source_seed
from testkit.fakes.ai_source import locked_folders, tree_removal  # noqa: F401  (fixtures)

BASE_FILES = {
    "app/main.py": "import sys\n# TODO: validate\nprint('hi')\n",
    "docs/readme.md": "# readme\nTODO later\n",
    "shared.txt": "base\n",
}


class Source:
    """One project with one Flow and a git repository (branch ``main``, one commit) as its source root."""

    def __init__(self, project: dict, flow: dict, owner: dict, root):
        self.project, self.flow, self.owner, self.root = project, flow, owner, root

    @property
    def project_id(self) -> str:
        return self.project["project_id"]

    def put(self, rel: str, data):
        """Write ``data`` (bytes or text) at ``rel`` in the source root, creating folders."""
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def get(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def git(self, *args: str) -> str:
        return git.run(list(args), self.root)

    def commit(self, rel: str, text: str, message: str) -> str:
        """Commit ``text`` as ``rel`` on the checked-out branch and return the new head."""
        self.put(rel, text)
        self.git("add", "-A")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def grant(self, scopes, *, status: str = "active", expires_at: str | None = None,
              report_doc_id: str | None = None) -> str:
        """A stored remote-tool grant with ``scopes``; returns the raw bearer token that opens it."""
        return source_seed.remote_grant(self.project_id, self.owner["user_id"], scopes, status=status,
                                        expires_at=expires_at, report_doc_id=report_doc_id)

    def document(self, type_code: str) -> dict:
        return seed.documents.create_document(self.flow, self.owner, type_code=type_code, status="open")

    def worker_token(self, doc_type: str = "TR", *, action_scope: str = "edit", locale: str | None = None) -> dict:
        """The token issue result of a worker writing a ``doc_type`` document of the Flow (``raw_token``, ``token_id``)."""
        from flowgate.account.identity.tokens import service as tokens

        document = self.document(doc_type)
        return tokens.issue(project=self.project_id, group_id=self.flow["group_id"], action_scope=action_scope,
                            doc_ref=document["doc_id"], issued_to=self.owner["user_id"], continuation_locale=locale)

    def plain_token(self, action_scope: str = "edit", *, locale: str | None = None) -> dict:
        """A worker token bound to no document and no Flow: it only ever reads (``read``, ``grep``)."""
        from flowgate.account.identity.tokens import service as tokens

        return tokens.issue(project=self.project_id, group_id=None, action_scope=action_scope, doc_ref=None,
                            issued_to=self.owner["user_id"], continuation_locale=locale)

    def chat_token(self) -> dict:
        """The token of a chat (CH) of the Flow, with the default read-only source access."""
        from flowgate.account.identity.tokens import service as tokens

        chat = seed.conversations.create_conversation(self.flow, self.owner)
        return tokens.issue(project=self.project_id, group_id=self.flow["group_id"], action_scope="chat",
                            doc_ref=chat["doc_id"], issued_to=self.owner["user_id"])


@pytest.fixture
def source(store, admin_user) -> Source:
    from flowgate.infra.storage.paths import src_root

    project = seed.projects.create_project(admin_user, name="srcproj")
    flow = seed.flows.create_flow(project)
    root = src_root(project["project_name"], "main")
    root.mkdir(parents=True)
    git.run(["init", "-b", "main"], root)
    handle = Source(project, flow, admin_user, root)
    for rel, text in BASE_FILES.items():
        handle.put(rel, text)
    git.run(["add", "-A"], root)
    git.run(["commit", "-m", "init"], root)
    return handle


@pytest.fixture
def remote(api_client):
    """``remote(token, operation, body)``: POST ``/remote/<operation>`` and return ``(status, json)``."""
    def call(token, operation, body=None):
        response = api_client(token=token).post(f"/api/v1/remote/{operation}", json={} if body is None else body)
        return response.status_code, response.json()
    return call


@pytest.fixture
def op_log(store):
    """``op_log()``: the operation history rows, oldest first (read through the testkit)."""
    return source_seed.op_log_rows
