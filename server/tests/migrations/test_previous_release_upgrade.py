"""A database at the previous release's schema, holding data, reaches the latest schema.

The previous release is the set of migration files up to ``PREVIOUS_RELEASE_LAST``. The data is a
set of workspaces and teams that exercises migration 217, which rebuilds ``teams`` and renames
clashing team names.
"""
import pytest

from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import DIALECTS, PREVIOUS_RELEASE_LAST, TEAM_NAMES_AFTER_UPGRADE


@pytest.fixture(scope="module")
def previous_release_sqlite_file(tmp_path_factory):
    """The SQLite database as the previous release left it, with the teams seeded; tests copy it."""
    workdir = tmp_path_factory.mktemp("previous-release")
    folder = migration_seed.previous_release_directory("sqlite", workdir)
    with migration_seed.open_scratch("sqlite", workdir, keep=True) as scratch:
        scratch.apply_old_files(folder)
        migration_seed.seed_workspace_teams(scratch)
    yield scratch.path
    scratch.path.unlink(missing_ok=True)


@pytest.fixture
def previous_release(database_kind, request, tmp_path):
    """A scratch database at the previous release's schema with workspaces and teams in it."""
    if database_kind == "sqlite":
        template = request.getfixturevalue("previous_release_sqlite_file")
        with migration_seed.open_scratch("sqlite", tmp_path, template=template) as scratch:
            yield scratch
        return
    with migration_seed.open_scratch(database_kind, tmp_path) as scratch:
        scratch.apply_old_files(migration_seed.previous_release_directory(database_kind, tmp_path))
        migration_seed.seed_workspace_teams(scratch)
        yield scratch


@pytest.fixture
def upgraded(previous_release):
    """The previous release's database after every later file was applied."""
    previous_release.apply_old_files()
    return previous_release


@pytest.mark.parametrize("dialect", DIALECTS)
def test_previous_release_marker_is_a_shipped_file_with_later_files_after_it(dialect):
    names = sorted(migration_seed.migration_names(dialect))

    assert PREVIOUS_RELEASE_LAST in names
    assert names[-1] > PREVIOUS_RELEASE_LAST


def test_previous_release_database_holds_exactly_the_files_up_to_the_marker(previous_release, database_kind):
    expected = {name for name in migration_seed.migration_names(database_kind) if name <= PREVIOUS_RELEASE_LAST}

    assert previous_release.applied_files() == expected


def test_upgrade_applies_every_later_file_and_records_it(previous_release, database_kind):
    assert previous_release.apply_old_files() == []

    assert previous_release.applied_files() == migration_seed.migration_names(database_kind)


def test_upgrade_preserves_the_already_shipped_auth_header_migration(previous_release, database_kind, tmp_path):
    name = "217_agent_job_auth_header.sql"
    folder = tmp_path / "main-security-patch"
    folder.mkdir()
    source = migration_seed.MIGRATIONS_ROOT / database_kind / name
    (folder / name).write_bytes(source.read_bytes())
    previous_release.apply_old_files(folder, repair=False)
    assert name in previous_release.applied_files()

    assert previous_release.apply_old_files() == []

    assert previous_release.applied_files() == migration_seed.migration_names(database_kind)
    assert "auth_header" in previous_release.schema()["tables"]["agent_jobs"]


def test_upgrade_leaves_the_schema_a_fresh_install_has(upgraded, latest_database):
    fresh = latest_database.schema()
    result = upgraded.schema()

    del fresh["tables"]["alembic_version"]
    assert result["tables"] == fresh["tables"]
    assert result["indexes"] == fresh["indexes"]


def test_clashing_team_names_become_unique_across_the_install(upgraded):
    rows = upgraded.query("SELECT team_id, name FROM teams")

    assert {row["team_id"]: row["name"] for row in rows} == TEAM_NAMES_AFTER_UPGRADE


def test_every_team_stays_linked_to_its_old_workspace_as_a_member(upgraded):
    rows = upgraded.query("SELECT workspace_id, team_id, role FROM workspace_teams")

    assert {(row["workspace_id"], row["team_id"], row["role"]) for row in rows} == {
        ("ws_a", "team_a1", "member"), ("ws_a", "team_a2", "member"),
        ("ws_b", "team_b1", "member"), ("ws_b", "team_b2", "member")}


def test_team_members_roles_and_users_keep_every_row(upgraded):
    members = upgraded.query("SELECT team_id, user_id FROM team_members")
    roles = upgraded.query("SELECT team_id, project_id FROM team_project_roles")
    users = upgraded.query("SELECT user_id FROM users WHERE user_id IN ('u1', 'u2')")

    assert {(row["team_id"], row["user_id"]) for row in members} == {
        ("team_a1", "u1"), ("team_a1", "u2"), ("team_b1", "u1")}
    assert {(row["team_id"], row["project_id"]) for row in roles} == {("team_a2", "proj_a")}
    assert len(users) == 2


def test_team_names_stay_unique_after_the_upgrade(upgraded):
    upgraded.add_global_team("team_new", "Fresh")

    with pytest.raises(upgraded.rejection):
        upgraded.add_global_team("team_other", "Solo")

    assert [row["name"] for row in upgraded.query("SELECT name FROM teams WHERE team_id = ?", ["team_other"])] == []
