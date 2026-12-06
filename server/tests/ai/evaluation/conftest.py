"""Shared setup of the AI evaluation tests: two system AI connections (target and judge) and a plain user.

Evaluations in a given stage come from ``seed.ai_evaluation``; runs of the worker use ``evaluation_run``
(scripted provider answers, worker threads ended with the test).
"""
import shutil

import pytest

from testkit import seed
from testkit.fakes.ai_evaluation import evaluation_run, worker_launch_fails  # noqa: F401  (fixtures)
from testkit.fakes.ai_providers import connection_transport  # noqa: F401  (fixture evaluation_run is built on)

EVALUATIONS = "/api/v1/ai-evaluations"
SETS = "/api/v1/ai-evaluation-sets"


@pytest.fixture(autouse=True)
def drop_database_copy(tmp_path):
    """The store fixture copies the migrated database for every test into tmp_path, and pytest keeps it until the
    session ends; remove it at once so that a long run does not fill the disk quota."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture
def target(store):
    return seed.providers.register_provider(name="Target AI")


@pytest.fixture
def judge(store):
    return seed.providers.register_provider(name="Judge AI")


@pytest.fixture
def worker_user(store):
    """A signed-up user without system.settings.manage."""
    return seed.users.create_user()
