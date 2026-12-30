"""Chat runs: a live chat AI run as the invoke engine keeps it, without starting a provider.

The chat document routes accept a chat token only while the run it is bound to is live in the
engine's in-memory run registry (``ai.invoke.engine.runtime.get_run_record``). ``chat_runs``
registers such a record for a test and removes it afterwards; no process or provider is started.
"""
from __future__ import annotations

import itertools

import pytest

_numbers = itertools.count(1)


class ChatRuns:
    def __init__(self, svc):
        self._svc = svc
        self.run_ids: list[str] = []

    @staticmethod
    def new_id() -> str:
        return f"aiv_chat_fake_{next(_numbers)}"

    def start(self, run_id: str, token: dict, chat_doc: dict, user: dict, **fields) -> dict:
        """Register the live chat run ``run_id`` whose current token is ``token`` (a ``seed.flow_card.chat_token``)."""
        run = {"run_id": run_id, "action_scope": "chat", "doc_ref": chat_doc["doc_id"],
               "project_id": chat_doc["project_id"], "group_id": chat_doc["group_id"],
               "token_id": token["token_id"], "current_token_id": token["token_id"],
               "issued_to": user["user_id"], "status": "running", "finished_at": None, **fields}
        with self._svc._runs_lock:
            self._svc._runs[run_id] = run
        self.run_ids.append(run_id)
        return run

    def finish(self, run_id: str) -> None:
        with self._svc._runs_lock:
            run = self._svc._runs.get(run_id)
            if run is not None:
                run["status"] = "finished"

    def remove_all(self) -> None:
        with self._svc._runs_lock:
            for run_id in self.run_ids:
                self._svc._runs.pop(run_id, None)


@pytest.fixture
def chat_runs():
    """A ``ChatRuns`` registry for this test: ``chat_runs.start(run_id, token, chat_doc, user)``."""
    from flowgate.ai.invoke.engine import runtime

    runs = ChatRuns(runtime._svc())
    try:
        yield runs
    finally:
        runs.remove_all()


# ── refusals the chat document create route answers (``document_edit.chat.documents``) ──

@pytest.fixture
def no_document_create(monkeypatch):
    """``no_document_create(user)``: from then on the RBAC check answers no to ``project.document.create`` for
    ``user``; every other permission and user keep the real answer."""
    from flowgate.account.identity.rbac import permission

    real = permission.has_permission
    denied: set[str] = set()

    def answer(user_id, project_id, permission_id):
        if permission_id == "project.document.create" and user_id in denied:
            return False
        return real(user_id, project_id, permission_id)

    monkeypatch.setattr(permission, "has_permission", answer)
    return lambda user: denied.add(user["user_id"])


class RootCreate:
    """The workflow root create service (``process.create_workflow_root``) the chat create route calls."""

    def __init__(self, monkeypatch):
        from flowgate.workspace.document.workflow import process

        self._monkeypatch, self._process, self._real = monkeypatch, process, process.create_workflow_root

    def refuse(self, *errors) -> None:
        """Answer every create with ``status: error`` and ``errors``; nothing is made."""
        self._monkeypatch.setattr(self._process, "create_workflow_root",
                                  lambda **_request: {"status": "error", "errors": list(errors)})

    def restore(self) -> None:
        self._monkeypatch.setattr(self._process, "create_workflow_root", self._real)


@pytest.fixture
def root_create(monkeypatch):
    """``root_create.refuse("reason")`` / ``root_create.restore()``."""
    return RootCreate(monkeypatch)


# ── people and a Flow of the flow/card tests (test files import these fixtures by name) ──

@pytest.fixture
def card_project(app, admin_user):
    """A project of ``admin_user``. Takes ``app`` so that the server configuration is loaded the way every
    client test loads it (its first import mirrors FLOWGATE_* settings into the environment)."""
    from testkit import seed

    return seed.projects.create_project(admin_user)


@pytest.fixture
def card_flow(card_project, storage_root):
    """A new Flow of ``card_project``; its card documents are filed in this test's storage."""
    from testkit import seed

    return seed.flows.create_flow(card_project)


@pytest.fixture
def outsider(store):
    """A worker with no role on the project."""
    from testkit import seed

    return seed.users.create_user()


@pytest.fixture
def viewer(card_project):
    """A user who may read the project's documents but not create or change them."""
    from testkit import seed

    return seed.users.create_user(project_roles=[{"project_id": card_project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def chat_session(card_flow, admin_user, chat_runs):
    """``chat_session(mode="read_only", user=admin_user)``: a conversation of ``card_flow``, the user's chat token
    issued in ``mode`` and its live chat run, ``fields`` set on its record. Returns ``{"token", "raw", "run",
    "chat_doc"}``."""
    from testkit import seed
    from testkit.seed import flow_card

    def make(mode: str = "read_only", user: dict | None = None, **fields) -> dict:
        user = user or admin_user
        flow_card.chat_mode(user, card_flow, mode)
        conversation = seed.conversations.create_conversation(card_flow, user)
        chat_doc = flow_card.document(flow_card.conversation_doc_id(conversation))
        run_id = chat_runs.new_id()
        token = flow_card.chat_token(conversation, user, ai_run_id=run_id)
        run = chat_runs.start(run_id, token, chat_doc, user, **fields)
        return {"token": token, "raw": token["raw_token"], "run": run, "chat_doc": chat_doc}

    return make


@pytest.fixture
def broken_settlement(monkeypatch):
    """``broken_settlement()``: from then on a settlement of a run does its work and then fails, so the savepoint or the
    Flow guard it runs in rolls back."""
    from flowgate.flow.graph.engine.run import apply

    real = apply.settle_run

    def install():
        def settle(ctx):
            real(ctx)
            raise RuntimeError("settlement failed")

        monkeypatch.setattr(apply, "settle_run", settle)

    return install


@pytest.fixture
def before_guarded_save(monkeypatch):
    """``before_guarded_save(step)``: ``step()`` runs once when the next document save has passed its first checks and
    is about to take its guard, as another request that commits right there does."""
    from flowgate.flow.card.document_edit.rules import boundary

    steps, enter = [], boundary.enter

    def entered(*args, **kwargs):
        if steps:
            steps.pop()()
        return enter(*args, **kwargs)

    monkeypatch.setattr(boundary, "enter", entered)
    return steps.append


@pytest.fixture
def fail_orphan_draft_scan(monkeypatch):
    """Install a failing orphan-draft scan after the caller has prepared its Flow."""
    from flowgate.flow.card.documents import lines

    def install():
        def boom(_flow_id):
            raise RuntimeError("scan failed")

        monkeypatch.setattr(lines, "orphan_drafts", boom)

    return install
