"""Data builders. They call the real service functions wherever one exists.

    from testkit import seed
    user = seed.users.create_user()
    project = seed.projects.create_project(user)
    flow = seed.flows.create_flow(project)

Every builder needs the ``store`` fixture (or ``client``, which includes it) to be active.
"""
from testkit.seed import cards, documents, flows, projects, users

__all__ = ["cards", "documents", "flows", "projects", "users"]
