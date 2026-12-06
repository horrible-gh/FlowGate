"""The Git integration tables and the columns later files added to them exist in the latest schema."""
import pytest

GIT_TABLES = ("remote_tool_grant", "git_merge_session", "project_git_config")


def test_git_integration_tables_exist(latest_database):
    tables = set(latest_database.schema()["tables"])

    assert sorted(set(GIT_TABLES) - tables) == []


@pytest.mark.parametrize(("table", "column"), [
    ("remote_tool_grant", "group_id"),
    ("git_merge_session", "finalize_action"),
    ("project_git_config", "author_name"),
    ("project_git_config", "author_email"),
])
def test_column_a_later_file_added_exists(latest_database, table, column):
    assert column in latest_database.schema()["tables"][table]
