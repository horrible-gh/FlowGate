"""drop retired tables"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261224_0640_f693'
down_revision = '20261223_1635_1990'
rollback = "restore"

# Six tables and two views that no code reads or writes any more:
#   snapshot_requests, snapshot_usages      source snapshot requests and their usage history (feature removed)
#   tv_scenarios, v_tv_progress, v_tv_open  scenario rows and progress of the old test verification documents
#   user_chat_source_access_legacy_177      per-user chat modes from before modes were kept per Flow
#   legacy_admission_gate                   bridge between the old Git mutexes and resource_lock
#   resource_reservation                    lock reservations that were never put to use
# The views go first because they read tv_scenarios. No foreign key points at any of the tables.
# The rows are not kept. IF EXISTS lets a run that was cut off on MariaDB be repeated.
sqlite = [
    "DROP VIEW IF EXISTS v_tv_open",
    "DROP VIEW IF EXISTS v_tv_progress",
    "DROP TABLE IF EXISTS tv_scenarios",
    "DROP TABLE IF EXISTS snapshot_usages",
    "DROP TABLE IF EXISTS snapshot_requests",
    "DROP TABLE IF EXISTS user_chat_source_access_legacy_177",
    "DROP TABLE IF EXISTS legacy_admission_gate",
    "DROP TABLE IF EXISTS resource_reservation",
]
mysql = [
    "DROP VIEW IF EXISTS v_tv_open",
    "DROP VIEW IF EXISTS v_tv_progress",
    "DROP TABLE IF EXISTS tv_scenarios",
    "DROP TABLE IF EXISTS snapshot_usages",
    "DROP TABLE IF EXISTS snapshot_requests",
    "DROP TABLE IF EXISTS user_chat_source_access_legacy_177",
    "DROP TABLE IF EXISTS legacy_admission_gate",
    "DROP TABLE IF EXISTS resource_reservation",
]
postgres = [
    "DROP VIEW IF EXISTS v_tv_open",
    "DROP VIEW IF EXISTS v_tv_progress",
    "DROP TABLE IF EXISTS tv_scenarios",
    "DROP TABLE IF EXISTS snapshot_usages",
    "DROP TABLE IF EXISTS snapshot_requests",
    "DROP TABLE IF EXISTS user_chat_source_access_legacy_177",
    "DROP TABLE IF EXISTS legacy_admission_gate",
    "DROP TABLE IF EXISTS resource_reservation",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
