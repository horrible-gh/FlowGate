"""AI start requests (``POST /ai-invoke/start``): an accepted request of every scope, and a start that ends on demand.

    scene.request("test_run")                  # makes the scope's document and returns the JSON of an accepted start
    scene.start(client, provider_process, request)   # starts it: the answer and its worker's token
    scene.holdings()                           # tokens, folders and leases, to compare before and after a request
    start_engine.fails(LookupError("gone"))    # the next starts raise instead of admitting a run
    start_engine.meanwhile(step)               # ``step()`` runs while the next start is being admitted
    recovery_hooks.exec_id = "exec-1"          # a review loop start is bound to this execution
    conflict_commits.text = "..."              # the commit list a conflict mention may carry

The stand-ins replace attributes of the modules the start asks (the invoke service, the Graph hooks, the conflict
service), never a name inside the start route's own files. ``scene`` replaces none of them; it only lets a held run
stay held for as long as a test starts runs.
"""
from __future__ import annotations

import inspect

import pytest

from testkit import git, seed, wait
from testkit.fakes import ai_invoke as ai_processes

# A held run that gives up calls its provider again and takes the step of the start being made, whose own run then
# never reports: the hold has to outlast every start of a test.
HELD_WHILE_STARTING_SECONDS = 90


class StartScene:
    """One project's Flow with the documents the scopes start on, each made when it is first asked for."""

    def __init__(self, storage_root, project, owner, git_remote):
        self.storage_root, self.project, self.owner = storage_root, project, owner
        self._git_remote = git_remote
        self._made: dict = {}

    def beside(self) -> "StartScene":
        """A scene of the same project with a Flow of its own, so its run does not wait for this one's."""
        return StartScene(self.storage_root, self.project, self.owner, self._git_remote)

    def _once(self, name, make):
        if name not in self._made:
            self._made[name] = make()
        return self._made[name]

    @property
    def flow(self) -> dict:
        return self._once("flow", lambda: seed.flows.create_flow(self.project, title="Start flow"))

    @property
    def document(self) -> dict:
        """The Flow's first document, an open investigation (N)."""
        return self._once("document", lambda: seed.documents.create_document(
            self.flow, self.owner, type_code="N", title="Billing plan", status="open", seq=1))

    def _filed(self, type_code, **fields) -> dict:
        from testkit.seed import flow_workflow

        assert self.document
        return flow_workflow.filed_document(self.flow, self.owner, type_code=type_code, **fields)

    @property
    def root(self) -> dict:
        """A requirement whose workflow is not decided."""
        return self._once("root", lambda: self._filed("R"))

    @property
    def decided_root(self) -> dict:
        """The requirement with a decided workflow of two design steps."""
        from testkit.seed import ai_invoke

        self._once("steps", lambda: ai_invoke.decide_sequence(self.root))
        return self.root

    @property
    def scenario(self) -> dict:
        """An approved test specification."""
        from testkit.seed import delivery_verify

        return self._once("scenario", lambda: self._filed(
            "TS", body=delivery_verify.SPEC_BODY, doc_review_status="approved"))

    @property
    def conversation(self) -> dict:
        assert self.document
        return self._once("conversation", lambda: seed.conversations.create_conversation(self.flow, self.owner))

    def _connect_git(self):
        from testkit.seed import delivery_gate

        def connect():
            if "flow" in self._made:
                raise AssertionError("connect git before the Flow is made")
            delivery_gate.connect_git(self.project, self._git_remote("main"))
            return delivery_gate.base_checkout(self.project)
        return self._once("base", connect)

    def dirty_base(self) -> str:
        """Change a tracked file of the base checkout and return its name."""
        (self._connect_git() / "shared.txt").write_text("changed\n", encoding="utf-8")
        return "shared.txt"

    def merging_base(self) -> None:
        """Leave the base checkout in a merge that stopped on a conflict."""
        root = self._connect_git()
        for branch, text in (("other", "other\n"), ("main", "ours\n")):
            git.run(["checkout", *(["-b"] if branch == "other" else []), branch], root)
            (root / "shared.txt").write_text(text, encoding="utf-8")
            git.run(["commit", "-am", text.strip()], root)
        with pytest.raises(AssertionError):     # git ends with an error on the conflict
            git.run(["merge", "other"], root)

    @property
    def conflict(self) -> dict:
        """The Flow's open merge session, stopped on ``shared.txt``."""
        from flowgate.infra.git.worktree import service as worktree
        from testkit.seed import delivery_gate

        def stop():
            self._connect_git()
            state = delivery_gate.open_worktree(self.flow)
            path = delivery_gate.worktree_path(self.flow, state)
            # The first run that reads source resets the worktree; a merge can only stop after it.
            synced = worktree.ensure_initial_group_source_sync(
                self.project["project_id"], self.flow.get("module") or "none", self.flow["group_id"])
            if not synced["performed"]:
                raise AssertionError(f"worktree not synced: {synced}")
            return delivery_gate.card_merge_conflict({**self.flow, "branch": state["branch"], "path": path})
        return self._once("conflict", stop)

    def request(self, scope: str, **fields) -> dict:
        """The JSON of a start of ``scope`` the server accepts; ``fields`` are added to it or replace its values."""
        if scope == "resolve_base_dirty":
            self.dirty_base()
        if scope == "resolve_conflict":
            fields = {"merge_id": self.conflict["merge_id"], "doc_ref": None, **fields}
        if "doc_ref" not in fields:
            fields["doc_ref"] = self._document_of(scope)["doc_id"]
        return {"project": self.project["project_id"], "module": self.flow.get("module") or "none",
                "group": self.flow["group_id"].rsplit(".", 1)[1], "action_scope": scope, "mode": "single", **fields}

    def _document_of(self, scope: str) -> dict:
        if scope == "workflow_decide":
            return self.root
        if scope == "workflow_sequence_edit":
            return self.decided_root
        if scope == "test_run":
            return self.scenario
        if scope == "failure_origin_review":
            from testkit.seed import delivery_verify

            self._once("failed_run", lambda: delivery_verify.make_run(self.scenario, "failed"))
            return self.scenario
        return self.conversation if scope == "chat" else self.document

    def chain(self, **fields) -> dict:
        """The JSON of a continuous start that walks both steps of the decided requirement."""
        return self.request("new", **{"doc_ref": self.decided_root["doc_id"], "mode": "continuous",
                                      "continuation_target_seq": 2, **fields})

    def review_loop(self, provider: dict, *, scope: str = "review", status: str = "pending_review") -> dict:
        """The JSON of a document review loop start on ``document``, put in review status ``status``."""
        from testkit.seed import flow_workflow

        flow_workflow.set_review_status(self.document, status)
        return self.request(scope, document_review_loop={
            "review_count": 1, "reviewer_provider_id": provider["id"], "review_criteria": "document_type_default",
            "rework_provider_id": provider["id"], "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0,
            "total_timeout_sec": 3600})

    def finalize_merge(self) -> int:
        """The id of an open merge session of the kind that keeps a person's automatic choice (no merge is run)."""
        from flowgate.delivery.gate.repository import git_integration
        from testkit.seed import delivery_gate

        self._connect_git()
        delivery_gate.open_worktree(self.flow)
        return git_integration.create_session(self.flow["group_id"], ["shared.txt"])

    @staticmethod
    def merge_context(merge_id: int) -> dict:
        """What is kept with the merge session."""
        from flowgate.delivery.gate.repository import git_integration

        return git_integration.session_context(git_integration.get_session(merge_id))

    def start(self, client, provider_process, request: dict, headers: dict | None = None) -> tuple[dict, dict]:
        """Start ``request`` and return ``(answer, token)`` once its worker runs: the start's answer and the stored
        token the worker was given."""
        from flowgate.account.identity.repository import tokens

        launched: dict[str, str] = {}
        # The run is held: one that ended without a result would call its provider again and take the next step.
        provider_process.pauses_at_boundary(work=lambda run: launched.setdefault(run["run_id"], run["token_id"]))
        response = client.post("/api/v1/ai-invoke/start", json=request, headers=headers)
        if response.status_code != 200:
            raise AssertionError(f"{request['action_scope']}: {response.status_code} {response.json()}")
        answer = response.json()
        wait.until(lambda: answer["run_id"] in launched, timeout=30,
                   message=f"{answer['run_id']} did not reach its provider")
        return answer, tokens.get_by_id(launched[answer["run_id"]])

    def project_lease(self) -> dict | None:
        from flowgate.ai.invoke.repository import project_ai_leases

        return project_ai_leases.get_active(self.project["project_id"])

    def replace_project_lease(self, run_id: str) -> None:
        """Another start takes the project lease away from the one that holds it."""
        from flowgate.ai.invoke.repository import project_ai_leases

        project_id = self.project["project_id"]
        held = project_ai_leases.get_active(project_id)
        if held:
            project_ai_leases.release(project_id, held["run_id"])
        if project_ai_leases.acquire(project_id, run_id) is None:
            raise AssertionError("project lease not taken")

    def tokens_with_folder(self) -> dict[str, dict]:
        """The stored token of every token folder there is, by token id."""
        from flowgate.account.identity.repository import tokens

        return {path.name: tokens.get_by_id(path.name) for path in self.storage_root.rglob("tok_*") if path.is_dir()}

    def holdings(self) -> dict:
        """What the project holds now: its token count, every storage folder and the run ids of its leases."""
        from flowgate.ai.invoke.repository import group_ai_leases

        group, project = group_ai_leases.get_active(self.flow["group_id"]), self.project_lease()
        return {
            "tokens": seed.tokens.count_in_project(self.project["project_id"]),
            "folders": sorted(str(path.relative_to(self.storage_root))
                              for path in self.storage_root.rglob("*") if path.is_dir()),
            "group_lease": group and group["run_id"], "project_lease": project and project["run_id"]}


@pytest.fixture
def scene(storage_root, project, admin_user, git_remote, monkeypatch):
    monkeypatch.setattr(ai_processes, "HOLD_LIMIT_SECONDS", HELD_WHILE_STARTING_SECONDS)
    return StartScene(storage_root, project, admin_user, git_remote)


class StartEngine:
    """The invoke service's ``start_run``, its instruction-review start and ``cancel_run``, played by the test."""

    def __init__(self, cancel_signature):
        self.calls: list[dict] = []
        self.review_calls: list[dict] = []
        self.cancelled: list[str] = []
        self.cancel_error: Exception | None = None
        self.review_start = None       # the answer of the instruction-review start; an exception is raised
        self._cancel_signature = cancel_signature
        self._error: Exception | None = None
        self._step = None
        self._run_id = "aiv2_played_0001"

    def fails(self, error: Exception) -> "StartEngine":
        self._error = error
        return self

    def admits(self, run_id: str = "aiv2_played_0001") -> "StartEngine":
        self._error, self._run_id = None, run_id
        return self

    def meanwhile(self, step) -> "StartEngine":
        self._step = step
        return self

    def start_run(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        step, self._step = self._step, None
        if step is not None:
            step()
        if self._error is not None:
            raise self._error
        return {"ok": True, "run_id": self._run_id, "status": "running"}

    def start_at_review(self, **kwargs):
        self.review_calls.append(kwargs)
        if isinstance(self.review_start, Exception):
            raise self.review_start
        return self.review_start

    def cancel_run(self, *args, **kwargs) -> dict:
        run_id = self._cancel_signature.bind(*args, **kwargs).arguments["run_id"]
        self.cancelled.append(run_id)
        if self.cancel_error is not None:
            raise self.cancel_error
        return {"ok": True, "run_id": run_id, "status": "cancelling"}


@pytest.fixture
def start_engine(store, monkeypatch):
    """A ``StartEngine`` in place of the invoke service's start and cancel. A call the real ``cancel_run`` would not
    take fails here the same way."""
    from flowgate.ai.invoke import service

    fake = StartEngine(inspect.signature(service.cancel_run))
    monkeypatch.setattr(service, "start_run", fake.start_run)
    monkeypatch.setattr(service, "start_chain_at_instruction_review", fake.start_at_review)
    monkeypatch.setattr(service, "cancel_run", fake.cancel_run)
    return fake


class RecoveryHooks:
    def __init__(self, call):
        self._call = call
        self.exec_id: str | None = None
        self.failed: list[tuple] = []

    def call(self, action, *args, **kwargs):
        if action == "request_result_recovery":
            return self.exec_id
        if action == "start_failed":
            exec_id, error = args
            self.failed.append((exec_id, type(error).__name__, str(error)))
            return None
        return self._call(action, *args, **kwargs)


@pytest.fixture
def recovery_hooks(store, monkeypatch):
    """The Graph execution hooks with a result recovery that answers ``exec_id``; ``failed`` lists the
    ``start_failed`` notices. Every other action reaches the real hooks."""
    from flowgate.flow.graph.ports import graph_execution_hooks

    fake = RecoveryHooks(graph_execution_hooks.call)
    monkeypatch.setattr(graph_execution_hooks, "call", fake.call)
    return fake


class ConflictCommits:
    text = ""

    def listed(self, *_args, **_kwargs) -> str:
        return self.text


@pytest.fixture
def conflict_commits(store, monkeypatch):
    """The commit list of a conflict's update merge, as the test sets it in ``text`` (the room limit is ignored)."""
    from flowgate.delivery.gate.merge import conflict

    fake = ConflictCommits()
    monkeypatch.setattr(conflict, "update_conflict_commits", fake.listed)
    return fake
