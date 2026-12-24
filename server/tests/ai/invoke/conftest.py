"""Shared setup of the AI invoke tests: a project with a Flow and a document, its users and a provider.

Runs start through ``POST /ai-invoke/start``; the provider process is the ``provider_process`` fake,
so no CLI or provider API runs. The ``provider`` fixture cancels and waits out every run of the
project at the end of a test, so no worker thread outlives it.
"""
import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from testkit import seed, wait
from testkit.fakes.account_identity import token_clock, token_revoke_fails  # noqa: F401  (fixtures)
from testkit.fakes.ai_invoke import (  # noqa: F401  (fixtures)
    chat_press_hold, provider_process, stop_check_hold, worktree_prepare_hold)

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="N", title="Billing plan", status="open")


@pytest.fixture
def outsider(store):
    """A signed-up user with no role in the project."""
    return seed.users.create_user()


@pytest.fixture
def viewer(project):
    """A project viewer: reads the project's documents, may not run AI."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


def _live_runs(project_id):
    return [run["run_id"] for run in ai_invoke_service.list_live_runs(project_id=project_id) or []
            if ai_invoke_service.is_run_live(run["run_id"])]


@pytest.fixture
def provider(storage_root, provider_process, project):
    """An enabled provider every project reaches; its executions are ``provider_process`` steps."""
    registered = seed.providers.register_provider(name="Invoke AI")
    yield registered
    provider_process.stop()
    for run_id in _live_runs(project["project_id"]):
        try:
            ai_invoke_service.cancel_run(run_id)
        except Exception:  # noqa: BLE001 -- a run that ended meanwhile is what we wait for
            pass
    wait.until(lambda: not _live_runs(project["project_id"]), timeout=15,
               message="an AI run of the test was still live")


@pytest.fixture
def body(project, flow, document):
    """``body(**fields)``: a start request for ``document``; ``fields`` override the defaults."""
    def make(**fields):
        request = {"project": project["project_id"], "module": flow.get("module") or "none",
                   "group": flow["group_id"].rsplit(".", 1)[1], "doc_ref": document["doc_id"],
                   "action_scope": "new", "mode": "single"}
        request.update(fields)
        return request
    return make


@pytest.fixture
def project_run(project, provider, provider_process):
    """``project_run(user)``: ``user``'s live project-scoped run, keyed ``<project>.none.0000`` with no Flow row."""
    def start(user):
        provider_process.runs_until_cancelled()
        started = ai_invoke_service.start_run(
            project_id=project["project_id"], module=None, group_id=f"{project['project_id']}.none.0000",
            doc_ref=project["project_id"], action_scope="resolve_base_dirty", mode="single",
            continuation_target_seq=None, continuation_review_mode=False, continuation_instruction_mode=None,
            continuation_locale=None, issued_to=user["user_id"],
            api_base_url="http://testserver", mention_builder=lambda token, scratch: "Classify the changed files.")
        wait.until(lambda: provider_process.calls, timeout=10)
        return started["run_id"]
    return start


@pytest.fixture
def finished():
    """``finished(run_id)``: wait until the run has ended and its record is stored, and return its detail."""
    def wait_for(run_id, timeout=15):
        def stored():
            # A run turns finished just before its record is saved, so "not live" alone is too early.
            run = ai_invoke_service.get_run_record(run_id)
            return run is None or (run.get("status") == "finished" and run.get("_record_persisted"))

        wait.until(stored, timeout=timeout, message=f"run {run_id} did not end")
        return ai_invoke_service.get_run_detail(run_id)
    return wait_for
