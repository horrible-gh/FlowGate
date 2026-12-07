"""Fixtures of the delivery/report tests: a project, a Flow, a card, callers with and without a role and TR/TR2 documents."""
import pytest

from testkit import seed
from testkit.fakes.delivery_report import reflection_attempts_unreadable, reverify_lost_race  # noqa: F401 -- fixtures
from testkit.seed import delivery_report


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    return seed.users.create_user()


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def member(project):
    """A developer on ``project`` who is not a system administrator."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def tr(flow, admin_user):
    return delivery_report.create_tr(flow, admin_user)


@pytest.fixture
def tr2(flow, admin_user, storage_root):
    """A TR2 proposal stored as its canonical file."""
    return delivery_report.create_tr2(flow, admin_user)


@pytest.fixture
def card(flow, admin_user):
    """The node key of one card on ``flow``."""
    return seed.cards.add_cards(flow, admin_user, ["Card A"])[0]["node_key"]


@pytest.fixture
def two_cards(flow, admin_user):
    """The node keys of two cards on ``flow``: ``(first, second)``."""
    nodes = seed.cards.add_cards(flow, admin_user, ["Card A", "Card B"])
    return nodes[0]["node_key"], nodes[1]["node_key"]


@pytest.fixture
def worker_token(member, tr):
    """Factory: a worker bearer of ``member`` bound to a document, ``worker_token(doc, scope)``."""
    def issue(doc=None, scope="edit"):
        return seed.tokens.issue_worker_token(doc or tr, member, action_scope=scope)["raw_token"]

    return issue


@pytest.fixture
def worktree_root(project, flow, git_remote, storage_root):
    """The folder of ``flow``'s managed worktree: its project is connected to a real repository (``main``)."""
    from testkit.seed import delivery_gate

    delivery_gate.connect_git(project, git_remote("main"))
    state = delivery_gate.open_worktree(flow)
    return delivery_gate.worktree_path(flow, state)


@pytest.fixture
def worktree_tr(tr, worktree_root):
    """``tr`` of a Flow whose project is connected to a real repository and whose branch worktree exists."""
    return tr


@pytest.fixture
def edit_tr2(flow, admin_user, worktree_root):
    """A TR2 proposal with one ready edit of ``README.md`` in ``flow``'s worktree."""
    return delivery_report.create_tr2(flow, admin_user, body=delivery_report.edit_body(flow, worktree_root))


@pytest.fixture
def draft_token(flow, admin_user):
    """The raw bearer of a TR(new) worker whose Self-check runs belong to it, not to a report yet."""
    return delivery_report.draft_owner(flow, admin_user)["raw_token"]
