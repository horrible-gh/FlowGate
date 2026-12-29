"""Fixtures of the flow/graph tests: a Flow in a project of the admin, an outsider, the AI node starter fake."""
import pytest

from flowgate.ai.invoke.engine import runtime
from flowgate.flow.graph.run.execution import store as ledger
from testkit import seed, wait
from testkit.seed import flow_graph
from testkit.fakes.card_test_report import code_runs_expected, overdue_marks, unreadable_code_runs  # noqa: F401
from testkit.fakes.flow_graph import (  # noqa: F401  (fixtures)
    ai_starts, run_stop_handler, undecided_policy, unwired_execution_hooks,
    keep_saved_draft, queued_draft_adoptions, draft_adoption_releases,
)
from testkit.fakes.infra_git import move_crash, source_card_crash  # noqa: F401  (fixtures)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project, storage_root, ai_starts):  # noqa: F811
    """A new Flow; its card documents go to this test's storage and AI cards reach ``ai_starts`` only."""
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    """A signed-in worker with no role on the project."""
    return seed.users.create_user()


@pytest.fixture
def card_ai(project, storage_root, admin_user, ai_executor):
    """A Flow whose run started the real AI of card ``a`` (``root -> a``); the AI execution is held running, so its
    token is live and bound to the run. The executor fake stands in for the provider launch, so the card's execution
    is acquired here for the AI run as that launch (``run.execution.service.launch``) acquires it.
    Returns ``{"flow", "run_id", "key", "root_doc_id", "token", "ai_run_id"}``."""
    flow = seed.flows.create_flow(project)
    ai_executor.hold()
    line = flow_graph.working_line(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)
    wait.until(lambda: ai_executor.calls, timeout=10, message="the card's AI never started")
    started = ai_executor.calls[0]["run"]
    started["graph_lease_token"] = ledger.acquire(started["graph_exec_id"], started["run_id"])
    yield {"flow": flow, "run_id": run["run_id"], "key": line["keys"]["a"], "root_doc_id": line["root_doc_id"],
           "token": started["raw_token"], "ai_run_id": started["run_id"]}
    ai_executor.release()
    wait.until(lambda: not runtime.is_run_live(started["run_id"]), timeout=10)


@pytest.fixture
def held_ai(ai_executor):
    """Every AI start of the test stays running (its run stays live) until the test ends."""
    ai_executor.hold()
    yield ai_executor
    ai_executor.release()
