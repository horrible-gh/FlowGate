"""Fixtures shared by the worker token tests."""
import pytest

from testkit import seed


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user)
