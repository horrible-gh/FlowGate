"""module work base ref"""
from alembic import op

from db_migration.statements import run_statements

revision = '20270101_1203_9c4e'
down_revision = '20261231_1800_s1d7'
rollback = "code_ok"

# project_modules  work_base_ref: the branch a new Flow of the Group starts from (NULL = not set)
sqlite = [
    "ALTER TABLE project_modules ADD COLUMN work_base_ref TEXT",
]

mysql = [
    "ALTER TABLE project_modules ADD COLUMN work_base_ref TEXT NULL",
]

postgres = [
    "ALTER TABLE project_modules ADD COLUMN work_base_ref TEXT",
]


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
