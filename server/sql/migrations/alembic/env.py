"""Runs the revisions on the engine that ``db_migration.runner`` passes in."""
from alembic import context

attributes = context.config.attributes

with attributes["engine"].connect() as connection:
    context.configure(connection=connection, transaction_per_migration=True,
                      on_version_apply=attributes.get("on_version_apply"))
    with context.begin_transaction():
        context.run_migrations()
