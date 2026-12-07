"""The fixed roles, the permission ids and the workspace roles that deploy SQL 214 registers."""

ALL4 = {"project.view", "project.document.read", "project.group.read", "project.git.read",
        "project.settings.read", "project.member.read"}
DEV = {"project.document.create", "project.document.update", "project.run", "project.git.write",
       "project.storage.write"}
REV = {"project.document.approve", "project.document.reject", "project.git.merge"}
ADM = {"project.document.delete", "project.group.manage", "project.settings.edit",
       "project.document_type.manage", "project.numbering.manage", "project.member.manage"}
PROJECT_PERMISSIONS = {
    "role_admin": ALL4 | DEV | REV | ADM,
    "role_developer": ALL4 | DEV,
    "role_reviewer": ALL4 | REV,
    "role_viewer": set(ALL4),
}
WORKSPACE_PERMISSIONS = {
    "owner": {"workspace.view", "workspace.member.manage", "workspace.team.manage", "workspace.admin",
              "workspace.project.create"},
    "admin": {"workspace.view", "workspace.member.manage", "workspace.team.manage", "workspace.project.create"},
    "member": {"workspace.view", "workspace.project.create"},
}
SYSTEM_PERMISSIONS = {"system.settings.read", "system.settings.manage", "system.user.read", "system.user.create",
                      "system.user.update", "system.user.disable", "system.user.assign_admin",
                      "system.workspace.create"}


def test_every_fixed_role_holds_exactly_its_project_permissions(latest_database):
    for role, expected in PROJECT_PERMISSIONS.items():
        rows = latest_database.query("SELECT permission_id FROM role_permissions WHERE role_id = ?", [role])

        held = {row["permission_id"] for row in rows if row["permission_id"].startswith("project.")}

        assert held == expected, role


def test_every_workspace_role_holds_exactly_its_workspace_permissions(latest_database):
    held = {}
    for row in latest_database.query("SELECT workspace_role, permission_id FROM workspace_role_permissions"):
        held.setdefault(row["workspace_role"], set()).add(row["permission_id"])

    assert held == WORKSPACE_PERMISSIONS


def test_every_permission_the_roles_use_is_registered(latest_database):
    registered = {row["permission_id"] for row in latest_database.query("SELECT permission_id FROM permissions")}
    used = set().union(*PROJECT_PERMISSIONS.values(), *WORKSPACE_PERMISSIONS.values(), SYSTEM_PERMISSIONS)

    assert sorted(used - registered) == []


def test_a_new_database_records_the_grant_migration_as_completed(latest_database):
    record = latest_database.query("SELECT status, summary FROM rbac_migrations WHERE migration_id = 'rbac_0090'")

    assert [row["status"] for row in record] == ["completed"]
    assert "fresh_install" in record[0]["summary"]
