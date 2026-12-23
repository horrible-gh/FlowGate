"""The list of allowed differences: its form, what it can excuse, and the one that ships."""
import pytest

from db_migration.compare import (Allowed, AllowedDifferencesError, Structure, compare_database,
                                  read_allowed_differences, structure_differences)

STATEMENTS = ["CREATE TABLE item (id INTEGER NOT NULL, name VARCHAR(20), CONSTRAINT pk_item PRIMARY KEY (id))"]
LEFT_OVER = ["CREATE TABLE old (id INTEGER NOT NULL, item_id INTEGER, CONSTRAINT pk_old PRIMARY KEY (id), "
             "CONSTRAINT fk_old FOREIGN KEY (item_id) REFERENCES item(id))",
             "CREATE INDEX idx_old ON old (item_id)"]


def allowed(*entries) -> list:
    return [Allowed(kind, name, "a reason") for kind, name in entries]


def names(differences) -> list:
    return [(difference.kind, difference.name) for difference in differences]


def test_left_over_table_needs_an_entry_for_each_key_and_index_too(scratch, filled):
    target = filled(scratch, STATEMENTS + LEFT_OVER)
    key = ("foreign key", "old(item_id)" if scratch.kind == "sqlite" else "old.fk_old")
    entries = [key, ("index", "idx_old"), ("table", "old")]

    alone = compare_database(target, STATEMENTS)
    table = compare_database(target, STATEMENTS, allowed=allowed(("table", "old")))
    full = compare_database(target, STATEMENTS, allowed=allowed(*entries, ("table", "not_there")))

    assert names(alone.differences) == entries
    assert (names(table.differences), names(table.allowed)) == (entries[:2], entries[2:])
    assert (names(full.differences), names(full.allowed)) == ([], entries)


@pytest.mark.parametrize("statement, name", [
    ("CREATE TABLE item (id INTEGER NOT NULL, CONSTRAINT pk_item PRIMARY KEY (id))", "missing: column item.name"),
    (STATEMENTS[0].replace("(20)", "(30)"), "different: column item.name")])
def test_entry_for_something_missing_or_different_is_an_error(scratch, filled, statement, name):
    target = filled(scratch, [statement, "CREATE TABLE old (x INTEGER)"])

    with pytest.raises(AllowedDifferencesError, match=name) as raised:
        compare_database(target, STATEMENTS, allowed=allowed(("column", "item.name"), ("table", "old")))

    assert names(raised.value.comparison.differences) == [("column", "item.name")]
    assert names(raised.value.comparison.allowed) == [("table", "old")]


def test_recorded_file_that_no_longer_exists_needs_an_entry(scratch, filled):
    target = filled(scratch, STATEMENTS)

    comparison = compare_database(target, STATEMENTS, unknown_records=["9_b.sql", "9_a.sql"],
                                  allowed=allowed(("record", "9_a.sql")))

    assert names(comparison.differences) == [("record", "9_b.sql")]


def test_version_table_of_alembic_is_no_difference(scratch, filled):
    target = filled(scratch, [*STATEMENTS, "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"])

    assert compare_database(target, STATEMENTS).differences == ()


BAD_LINES = {
    "wildcard": ("table | workflow_* | old", "exact name"),
    "wildcard of SQL": ("table | workflow_% | old", "exact name"),
    "every column": ("column | item.* | old", "exact name"),
    "column without its table": ("column | name | old", "exact name"),
    "no reason": ("table | old |", "no reason"),
    "only a kind": ("table", "exact name"),
    "unknown kind": ("tables | old | old", "is not one of"),
    "a row": ("row | projects.__SYSTEM__ | gone", "is not one of"),
    "twice": ("table | old | one\ntable | old | two", "line 2: .*twice"),
}


@pytest.mark.parametrize("case", BAD_LINES)
def test_line_that_is_not_an_exact_entry_is_refused(tmp_path, case):
    lines, message = BAD_LINES[case]
    path = tmp_path / "allowed.txt"
    path.write_text(lines + "\n", encoding="utf-8")

    with pytest.raises(AllowedDifferencesError, match=message) as raised:
        read_allowed_differences(path)

    assert raised.value.exit_code == 78


def test_comments_and_blank_lines_are_skipped_and_a_reason_may_hold_a_bar(tmp_path):
    path = tmp_path / "allowed.txt"
    path.write_text("# table | a | b\n\nunique | item(a, b) | one | two\n", encoding="utf-8")

    assert read_allowed_differences(path) == (Allowed("unique", "item(a, b)", "one | two"),)


def test_missing_list_is_an_error(tmp_path):
    with pytest.raises(AllowedDifferencesError):
        read_allowed_differences(tmp_path / "gone.txt")


KEYS_LEFT = {
    "sqlite": ["workflow_completion_dispatches(decision_id)", "workflow_completion_requests(decision_id)"],
    "postgres": ["workflow_completion_dispatches.workflow_completion_dispatches_decision_id_fkey",
                 "workflow_completion_requests.workflow_completion_requests_decision_id_fkey"]}
SEQUENCE_ITEMS = "CREATE TABLE workflow_sequence_items (item_id INTEGER, CONSTRAINT pk_items PRIMARY KEY (item_id))"
# The statements of the two files that release v0.1.1 had and later releases do not.
LEFT_BY_RELEASE = [
    "ALTER TABLE workflow_sequence_items ADD COLUMN slot_generation BIGINT NOT NULL DEFAULT 0",
    "ALTER TABLE workflow_sequence_items ADD COLUMN slot_decision_id VARCHAR(64) DEFAULT NULL",
    """CREATE TABLE workflow_completion_decisions (
    decision_id VARCHAR(64) PRIMARY KEY,
    sequence_id BIGINT NOT NULL,
    slot_id BIGINT NOT NULL,
    slot_generation BIGINT NOT NULL,
    result_doc_id VARCHAR(191) NOT NULL,
    document_revision INTEGER NOT NULL,
    decision_kind VARCHAR(32) NOT NULL CHECK (decision_kind = 'proceeded_unapproved'),
    actor_user_id VARCHAR(191) NOT NULL,
    decided_at VARCHAR(40) NOT NULL,
    invalidated_at VARCHAR(40),
    invalidation_reason TEXT,
    UNIQUE (sequence_id, slot_id, slot_generation)
)""",
    "CREATE INDEX idx_completion_decision_doc ON workflow_completion_decisions (result_doc_id)",
    """CREATE TABLE workflow_completion_requests (
    request_key VARCHAR(128) PRIMARY KEY,
    decision_id VARCHAR(64) NOT NULL REFERENCES workflow_completion_decisions(decision_id),
    requested_by VARCHAR(191) NOT NULL,
    requested_at VARCHAR(40) NOT NULL
)""",
    """CREATE TABLE workflow_completion_dispatches (
    dispatch_id VARCHAR(64) PRIMARY KEY,
    decision_id VARCHAR(64) NOT NULL REFERENCES workflow_completion_decisions(decision_id),
    chain_id VARCHAR(128) NOT NULL,
    stop_run_id VARCHAR(128) NOT NULL,
    execution_key VARCHAR(128) NOT NULL UNIQUE,
    state VARCHAR(32) NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','running','completed','retryable_failed','recovery_required','cancelled')),
    state_version BIGINT NOT NULL DEFAULT 0,
    run_id VARCHAR(128),
    token_id VARCHAR(128),
    stop_snapshot_json TEXT NOT NULL,
    error_code VARCHAR(128),
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    UNIQUE (decision_id, chain_id, stop_run_id)
)""",
    "CREATE INDEX idx_completion_dispatch_state ON workflow_completion_dispatches (state, updated_at)",
    """CREATE TABLE workflow_completion_basis (
    doc_id VARCHAR(191) PRIMARY KEY,
    basis_token VARCHAR(512) NOT NULL
)""",
]


def test_shipped_list_excuses_everything_an_older_release_left(scratch, filled):
    ledger = ["CREATE TABLE migrations (filename VARCHAR(255) NOT NULL PRIMARY KEY)",
              "CREATE TABLE totp_auth (user_id VARCHAR(191) NOT NULL PRIMARY KEY, enabled INTEGER NOT NULL)",
              "CREATE INDEX idx_totp_auth_enabled ON totp_auth (enabled)"]
    target = filled(scratch, [SEQUENCE_ITEMS, *LEFT_BY_RELEASE, *ledger])
    shipped = read_allowed_differences()
    other = KEYS_LEFT["postgres" if scratch.kind == "sqlite" else "sqlite"]

    comparison = compare_database(target, [SEQUENCE_ITEMS], allowed=shipped, unknown_records=[
        "143_workflow_completion_decisions.sql", "144_workflow_completion_basis.sql"])

    assert names(comparison.differences) == []
    assert sorted(names(comparison.allowed)) == sorted(
        (entry.kind, entry.name) for entry in shipped if entry.name not in other)


def test_shipped_list():
    found = {}
    for entry in read_allowed_differences():
        found.setdefault(entry.kind, set()).add(entry.name)

    assert found == {
        "table": {"migrations", "totp_auth", "workflow_completion_basis", "workflow_completion_decisions",
                  "workflow_completion_dispatches", "workflow_completion_requests"},
        "column": {"workflow_sequence_items.slot_decision_id", "workflow_sequence_items.slot_generation"},
        "index": {"idx_completion_decision_doc", "idx_completion_dispatch_state", "idx_totp_auth_enabled"},
        "foreign key": {*KEYS_LEFT["sqlite"], *KEYS_LEFT["postgres"]},
        "record": {"143_workflow_completion_decisions.sql", "144_workflow_completion_basis.sql"}}


def test_two_structures_are_compared_without_a_database_or_a_list():
    one = Structure({("table", "a"): "", ("column", "a.x"): "integer"}, {("table", "a"): "a", ("column", "a.x"): "a"})

    assert structure_differences(one, one) == []
    assert names(structure_differences(one, Structure())) == [("table", "a")]
