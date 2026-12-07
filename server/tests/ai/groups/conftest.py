"""Shared setup of the AI group tests: system AI, a user's own AI and three signed-in users.

``admin_user`` (and so ``client``) holds system.settings.manage and works on the administrator's groups;
``alice`` and ``bob`` are plain users who may build only their own groups.
"""
import shutil

import pytest

from testkit import seed
from testkit.seed import ai_groups as groups_seed


@pytest.fixture(autouse=True)
def drop_database_copy(tmp_path):
    """The store fixture copies the migrated database for every test into tmp_path, and pytest keeps it until the
    session ends; remove it at once so that a long run does not fill the disk quota."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture
def alice(store):
    return seed.users.create_user(username="alice")


@pytest.fixture
def bob(store):
    return seed.users.create_user(username="bob")


@pytest.fixture
def system_ai(store):
    return seed.providers.register_provider(name="System AI")


@pytest.fixture
def second_ai(system_ai):
    return seed.providers.register_provider(name="Second AI")


@pytest.fixture
def alice_ai(alice, system_ai):
    return groups_seed.create_personal_provider(alice, name="Alice AI")


@pytest.fixture
def group(system_ai):
    """An administrator's general group, empty."""
    return groups_seed.create_group(name="Core team")


@pytest.fixture
def role_group(system_ai):
    """The administrator's role group (with its common profile row)."""
    return groups_seed.create_group(name="Role settings", group_type="role")
