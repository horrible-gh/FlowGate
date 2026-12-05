"""Users, created through the user administration service."""
from __future__ import annotations

import itertools

DEFAULT_PASSWORD = "Testkit-Passw0rd!"
SYSTEM_ROLES = ("role_admin", "role_manager", "role_worker", "role_viewer")
_numbers = itertools.count(1)


def create_user(*, username: str | None = None, email: str | None = None,
                password: str = DEFAULT_PASSWORD, role_id: str = "role_worker",
                project_roles: list[dict] | None = None, created_by: str | None = None) -> dict:
    """Create an active user who can sign in at once.

    ``role_id`` is the system role; ``project_roles`` is a list of
    ``{"project_id": ..., "role_id": ...}`` direct project roles. The returned row also carries the
    plain ``password`` so that ``ApiClient.login`` can use it.
    """
    from flowgate.account.identity.users import admin

    name = username or f"user{next(_numbers)}"
    row = admin.create_user(
        {
            "username": name,
            "email": email or f"{name}@example.test",
            "password": password,
            "role_id": role_id,
            "first_login_required": 0,
            "project_roles": list(project_roles or []),
        },
        created_by=created_by,
    )
    return {**row, "password": password}


def create_admin(**overrides) -> dict:
    """Create a system administrator."""
    return create_user(role_id="role_admin", **overrides)
