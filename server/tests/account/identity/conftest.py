"""Fixtures shared by the account/identity tests."""
import base64
import shutil

import pytest

from testkit import seed
from testkit.fakes.account_identity import (  # noqa: F401 -- fixtures served to this folder
    database_ping_fails, fast_password_hashes, no_os_host, os_host, token_clock, user_made_meanwhile, wall_clock,
)


@pytest.fixture(autouse=True)
def cheap_password_hashes(fast_password_hashes):
    """Every identity test hashes passwords and recovery codes at the lowest bcrypt cost."""


@pytest.fixture(autouse=True)
def totp_encrypt_key(monkeypatch):
    """TOTP secrets are stored encrypted; a test host has no key configured."""
    monkeypatch.setenv("FLOWGATE_TOTP_ENCRYPT_KEY", base64.b64encode(b"t" * 32).decode())


@pytest.fixture(autouse=True)
def release_database_copy(tmp_path):
    """Delete this test's copy of the migrated database once the test is over.

    pytest keeps every test's temporary folder until the session ends; with a database copy in each of them a
    long run fills the disk. This fixture is set up before ``store`` and so torn down after it.
    """
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture(autouse=True)
def fresh_security_policy(release_database_copy, store):
    """The security policy is cached for ten seconds; every test starts from the defaults."""
    from flowgate.account.settings.system import security_policy

    security_policy.invalidate_cache()
    yield
    security_policy.invalidate_cache()


@pytest.fixture
def user(store):
    """A signed-in-capable worker without any project role."""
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


@pytest.fixture
def workspace_id(admin_user):
    """The default workspace, where seeded projects live."""
    from flowgate.account.identity.workspaces import service

    return service.ensure_default_workspace()["workspace_id"]


@pytest.fixture
def revision_of():
    """``revision_of(client, method, path, body)``: the revision an access change must quote.

    Every access change (members, project roles, workspace access) is applied against the revision that a
    preview of the same request reports.
    """

    def read(client, method, path, body=None):
        preview = client.request(method, path, params={"preview": "true"}, json=body)
        assert preview.status_code in (200, 201), preview.text
        return preview.json()["revision"]

    return read


@pytest.fixture
def member(client, workspace_id, user, revision_of):
    """``user`` added to the default workspace as a plain member."""
    body = {"user_id": user["user_id"], "role": "member"}
    path = f"/api/v1/workspaces/{workspace_id}/members"
    added = client.post(path, params={"revision": revision_of(client, "POST", path, body)}, json=body)
    assert added.status_code == 201, added.text
    return user


@pytest.fixture
def change(revision_of):
    """``change(client, method, path, body)``: apply an access change and return its ``result``."""

    def apply(client, method, path, body=None):
        revision = revision_of(client, method, path, body)
        response = client.request(method, path, params={"revision": revision}, json=body)
        assert response.status_code in (200, 201), response.text
        return response.json()["result"]

    return apply


@pytest.fixture
def team(client, change):
    """A system-wide team without members."""
    return change(client, "POST", "/api/v1/teams", {"name": "Core Team"})


@pytest.fixture
def linked_team(client, change, team, workspace_id):
    """``team`` added to the default workspace as a member team."""
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", {"role": "member"})
    return team


def project_member(project, role_id):
    """A user holding ``role_id`` directly on ``project``."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": role_id}])


@pytest.fixture
def project_admin(project):
    return project_member(project, "role_admin")


@pytest.fixture
def developer(project):
    return project_member(project, "role_developer")
