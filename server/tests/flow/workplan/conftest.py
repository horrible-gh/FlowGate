"""Fixtures of the flow/workplan tests: a Flow with a work plan, an outsider and a read-only viewer."""
import pytest

from testkit import seed
from testkit.fakes.flow_workplan import started_cards, unjudged_cards, unreadable_card_starts  # noqa: F401  (fixtures)
from testkit.fakes.flow_workplan_providers import effective_providers  # noqa: F401  (fixture)
from testkit.seed import flow_workplan


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project, storage_root):
    """A new Flow; its plan files are kept in this test's storage."""
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    """A signed-in worker with no role on the project."""
    return seed.users.create_user()


@pytest.fixture
def viewer(project):
    """A user who may read the project's documents but not change them."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def plan(flow, admin_user):
    """A work plan of ``flow`` with N x1 and T x2, nothing assigned."""
    return flow_workplan.create_plan(flow, admin_user)



@pytest.fixture
def unreadable(plan, storage_root):
    """``plan`` after its stored file became text that is not JSON."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])).write_text("not json", encoding="utf-8")
    return plan
