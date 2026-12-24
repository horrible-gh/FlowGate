"""Table and column names for SQLAlchemy Core statements.

Alembic owns the schema, so types, defaults, keys and constraints are not repeated here. Every column of a table is
listed: ``select(<table>)`` reads exactly these. A variable has the name of its table.
"""
from __future__ import annotations

from sqlalchemy import column, table

ai_groups = table("ai_groups", *map(column, (
    "ai_group_id", "name", "name_key", "name_key_hash", "description",
    "work_executor_provider_id", "reviewer_provider_id", "reworker_provider_id",
    "supervisor_member_id", "enabled", "default_key", "group_type", "role_group_key", "owner_user_id", "owner_key",
    "created_at", "updated_at")))

ai_group_members = table("ai_group_members", *map(column, (
    "member_id", "ai_group_id", "provider_id", "created_at")))

ai_group_roles = table("ai_group_roles", *map(column, (
    "role_id", "ai_group_id", "name", "name_key", "name_key_hash", "description", "criteria", "position",
    "created_at", "updated_at")))

ai_group_member_roles = table("ai_group_member_roles", *map(column, (
    "member_id", "role_id", "ai_group_id", "created_at")))

ai_group_runtime_bindings = table("ai_group_runtime_bindings", *map(column, (
    "ai_group_id", "slot", "provider_id", "updated_at")))

ai_group_role_profiles = table("ai_group_role_profiles", *map(column, (
    "ai_group_id", "type_key", "position",
    "instruction_kind", "instruction_provider_id", "instruction_provider_name",
    "execution_kind", "execution_provider_id", "execution_provider_name",
    "review_kind", "review_provider_id", "review_provider_name",
    "created_at", "updated_at", "review_count")))
