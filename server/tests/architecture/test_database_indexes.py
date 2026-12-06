"""Indexes of the latest SQLite schema that keep id changes and screen refreshes off full table scans.

* Every foreign key that points at ``documents`` or ``groups`` leads an index (or the primary key) of its table.
  Changing a document or group id checks every such reference when the transaction commits; a reference without an
  index makes each of those checks a full scan. References without one today are listed in
  ``allowlist/structure/restored/foreign_keys_without_index.txt``; the list only shrinks.
* The refresh indexes on ``documents`` and ``events`` survive every later rebuild of those tables, with their columns.

The schema is read from this test's copy of the migrated SQLite database; the other engines declare the same
indexes in their own files and are compared by ``tests/migrations``.
"""
import pytest

from testkit import db as testdb

LIST = "restored/foreign_keys_without_index"
PARENTS = ("documents", "groups")
REFRESH_INDEXES = {
    "idx_documents_group_seq": ("documents", ["group_id", "seq"]),
    "idx_documents_group_type_review": ("documents", ["group_id", "type_code", "doc_review_status"]),
    "idx_documents_prj_group_updated": ("documents", ["project_id", "group_id", "updated_at"]),
    "idx_documents_doc_type_status": ("documents", ["type_code", "status"]),
    "idx_events_type_doc_event": ("events", ["event_type", "doc_id", "event_id"]),
}


@pytest.fixture
def schema(store):
    if testdb.db_kind() != "sqlite":
        pytest.skip("reads the SQLite catalog; the other engines are compared by tests/migrations")
    return store


def rows(store, sql: str, params=None) -> list[dict]:
    return store._fetch_all(sql, params) or []


def tables(store) -> list[str]:
    found = rows(store, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return sorted(row["name"] for row in found)


def leading_columns(store, table: str) -> set[str]:
    """First column of every index of ``table`` and of its primary key."""
    leading = set()
    for index in rows(store, f"PRAGMA index_list('{table}')"):
        columns = rows(store, f"PRAGMA index_info('{index['name']}')")
        if columns:
            leading.add(min(columns, key=lambda column: column["seqno"])["name"])
    primary = sorted((row for row in rows(store, f"PRAGMA table_info('{table}')") if row["pk"]),
                     key=lambda row: row["pk"])
    if primary:
        leading.add(primary[0]["name"])
    return leading


def parent_references(store) -> list[tuple[str, str]]:
    """``(table, column)`` of every single-column foreign key to ``documents`` or ``groups``."""
    found = []
    for table in tables(store):
        for key in rows(store, f"PRAGMA foreign_key_list('{table}')"):
            if key["table"] in PARENTS and key["seq"] == 0:
                found.append((table, key["from"]))
    return found


def test_every_reference_to_documents_and_groups_leads_an_index(schema, ratchet):
    references = parent_references(schema)
    missing = {}
    for table, column in references:
        if column not in leading_columns(schema, table):
            missing[f"{table}.{column}"] = 1

    assert len(references) >= 50, f"foreign key discovery found only {len(references)} references"
    ratchet.check(LIST, missing)


def test_known_slow_references_are_found_as_foreign_keys(schema):
    references = set(parent_references(schema))

    assert {("events", "related_doc_id"), ("workflow_sequence_items", "source_doc_id"),
            ("tokens", "group_id")} <= references


@pytest.mark.parametrize("name", sorted(REFRESH_INDEXES))
def test_refresh_index_exists_with_its_columns(schema, name):
    table, columns = REFRESH_INDEXES[name]
    row = schema._fetch_one("SELECT tbl_name FROM sqlite_master WHERE type = 'index' AND name = ?", [name])

    assert row is not None and row["tbl_name"] == table
    found = sorted(rows(schema, f"PRAGMA index_info('{name}')"), key=lambda column: column["seqno"])
    assert [column["name"] for column in found] == columns
