import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.infra.git.locks import mutex
from testkit import seed


@pytest.fixture
def project(store):
    return seed.projects.create_project(seed.users.create_admin())


def test_project_without_a_merge_has_no_open_session(project):
    assert mutex.open_merge_session_of_project(project["project_id"]) is None


def test_base_checkout_is_free_while_no_merge_is_open(project):
    mutex.guard_base_free(project["project_id"])


def test_project_without_git_integration_has_no_merge_in_progress(project):
    assert mutex.base_merge_in_progress(project["project_id"]) is None


@pytest.mark.parametrize("group_id", [None, "", "flowgate.none.9999"])
def test_group_without_a_branch_merge_claim_is_free(store, group_id):
    mutex.guard_group_branch_merge_free(group_id)
