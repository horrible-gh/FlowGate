"""scratch retention one day"""
from alembic import op

from db_migration.statements import run_statements

revision = '20261231_1800_s1d7'
down_revision = '20261229_1130_p6s3'
rollback = "restore"

# The default retention is one day now. Only a stored pair of exactly 7 day is changed, and only by this one run:
# a value saved later, 7 day included, is kept.
sqlite = [
    """
UPDATE system_settings SET setting_value = '1'
WHERE setting_key = 'scratch_ttl_value' AND setting_value = '7'
    AND EXISTS (SELECT 1 FROM system_settings AS unit
                WHERE unit.setting_key = 'scratch_ttl_unit' AND unit.setting_value = 'day')
""",
]

mysql = [
    """
UPDATE system_settings AS amount
JOIN system_settings AS unit ON unit.setting_key = 'scratch_ttl_unit' AND unit.setting_value = 'day'
SET amount.setting_value = '1'
WHERE amount.setting_key = 'scratch_ttl_value' AND amount.setting_value = '7'
""",
]

postgres = [
    """
UPDATE system_settings SET setting_value = '1'
WHERE setting_key = 'scratch_ttl_value' AND setting_value = '7'
    AND EXISTS (SELECT 1 FROM system_settings AS unit
                WHERE unit.setting_key = 'scratch_ttl_unit' AND unit.setting_value = 'day')
""",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
