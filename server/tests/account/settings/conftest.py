"""Fixtures shared by the account/settings tests."""
import shutil

import pytest

from testkit import seed
from testkit.fakes.account_identity import fast_password_hashes  # noqa: F401 -- served to cheap_password_hashes
from testkit.fakes.account_settings import (  # noqa: F401 -- fixtures served to this folder
    api_wire, container_host, flaky_settings, help_dist, help_sources, memory_ui_settings, policy_ai,
    probe_process, recorded_ui_settings_sql, server_stop, signing_key_in_use, signing_key_unset, startup_file, unreachable_ui_settings,
    unreadable_designer_view, unwritable_startup_file,
)


@pytest.fixture(autouse=True)
def cheap_password_hashes(fast_password_hashes):
    """Users are created and signed in at the lowest bcrypt cost (see the identity conftest)."""


@pytest.fixture(autouse=True)
def release_database_copy(tmp_path):
    """Delete this test's copy of the migrated database once the test is over (see the identity conftest)."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_security_policy(release_database_copy, store):
    """Settings are cached for a few seconds; every test starts from empty caches."""
    from flowgate.account.settings.system import security_policy

    security_policy.invalidate_cache()
    yield
    security_policy.invalidate_cache()


@pytest.fixture
def user(store):
    """A signed-in-capable worker without any project role and without system rights."""
    return seed.users.create_user()


@pytest.fixture
def user_client(api_client, user):
    return api_client(user)


@pytest.fixture
def anon_client(api_client):
    return api_client()


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


# ── environment and stored runtime values ────────────────────────────────────

@pytest.fixture
def set_env(monkeypatch):
    """``set_env(name, value)`` sets an environment variable for this test only; ``None`` removes it."""
    def apply(name, value=None):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, str(value))
    return apply


@pytest.fixture
def no_storage_env(monkeypatch):
    """The storage root is not forced through FLOWGATE_STORAGE_DIR (the stored setting decides)."""
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR", raising=False)


@pytest.fixture
def saved_values_apply(monkeypatch):
    """Under TESTING=1 the server does not read saved runtime values; switch the documented test read on
    (``runtime_values.use_store_in_tests``) so that a saved value shows up where the server applies it."""
    from flowgate.account.settings.system import runtime_values

    monkeypatch.delenv("FLOWGATE_SELFCHECK_HOST_LIMIT", raising=False)
    runtime_values.use_store_in_tests(True)
    yield
    runtime_values.use_store_in_tests(False)

