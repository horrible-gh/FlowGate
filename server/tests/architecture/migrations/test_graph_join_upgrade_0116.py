"""F116-6: every database history reaches a node_type CHECK that admits both 'exec' and 'join', rows kept.

Flow F116 shipped its join card as 218_graph_lines.sql / 219_graph_join_card.sql. feature/v0.2.0 meanwhile claimed
216-220, and its 216_graph_command_cards.sql rebuilds the same CHECK with 'exec' and without 'join'. F116 therefore
moved its files to 221/222 and added 215a_graph_join_hold.sql / 223_graph_join_card_restore.sql.

Why the extra pair is needed (the "pre-merge F116 database" below):

* the boot rename repair (migration_rename_repair.find_renamed_migrations, pass 2: same slug, old name gone from disk)
  records 221_graph_lines / 222_graph_join_card as already applied under their old 218 / 219 names, so 222 never runs;
* 216 has not run on that database yet. Without 215a it fails on the first stored join card (SQLite: the copy into the
  rebuilt table; PostgreSQL / MySQL: ADD CONSTRAINT validating the rows), and the boot stops.

215a stores the join rows as 'custom' and writes them down before any 216 file; 223 widens the CHECK to the full list
and puts them back. These tests drive the real sqloader DatabaseMigrator and the boot's reconcile step
(config.run_migrations order) against SQLite.

The tests need feature/v0.2.0's 216_graph_command_cards.sql on disk, so they skip on a Flow tree that has not merged it.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

_SERVER_DIR = Path(__file__).resolve().parents[3]
if str(_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVER_DIR))

MIGRATIONS_DIR = _SERVER_DIR / "sql" / "migrations"
SQLITE_DIR = MIGRATIONS_DIR / "sqlite"
DIALECTS = ("sqlite", "postgres", "mysql")

HOLD = "215a_graph_join_hold.sql"
LINES = "221_graph_lines.sql"
JOIN = "222_graph_join_card.sql"
RESTORE = "223_graph_join_card_restore.sql"
F116_FILES = (HOLD, LINES, JOIN, RESTORE)
OLD_LINES = "218_graph_lines.sql"
OLD_JOIN = "219_graph_join_card.sql"

# Files feature/v0.2.0 added after the merge base of Flow F116 (99744e4): a pre-merge F116 database has none of them.
INTEGRATION_ONLY = (
    "216_graph_command_cards.sql",
    "217_chat_card_followup.sql",
    "218_ai_group_owners.sql",
    "218_system_env_paths.sql",
    "219_commit_reflections.sql",
    "220_user_policy_sections.sql",
)
# Later files that read columns of INTEGRATION_ONLY files: a pre-merge database has not seen them either.
AFTER_MERGE = ("224_chat_settings_scope.sql",)
FULL_LIST = "('document', 'gate', 'custom', 'exec', 'join')"
OLD_F116_LIST = "('document', 'gate', 'custom', 'join')"

pytestmark = pytest.mark.skipif(
    not (SQLITE_DIR / INTEGRATION_ONLY[0]).is_file(),
    reason="feature/v0.2.0 216_graph_command_cards.sql is not merged into this tree yet",
)


def _on_disk() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(SQLITE_DIR.glob("*.sql"))}


def _old_f116_join(body: str) -> str:
    """The pre-merge 219_graph_join_card.sql: the same rebuild with F116's own list (no 'exec')."""
    assert body.count(FULL_LIST) == 2, "222 의 CHECK 목록이 바뀌었다 — 옛 219 재현을 다시 맞춰야 한다"
    return body.replace(FULL_LIST, OLD_F116_LIST)


def _pre_merge_f116_files(*, new_names: bool = False) -> dict[str, str]:
    """Flow F116 before the merge: no feature/v0.2.0 216-220, the lines / join files under their old names.

    new_names=True: a database that booted this Flow after the move to 221/222 but before the merge.
    """
    disk = _on_disk()
    files = {n: b for n, b in disk.items() if n not in INTEGRATION_ONLY + AFTER_MERGE and n not in F116_FILES}
    if new_names:
        files[LINES] = disk[LINES]
        files[JOIN] = disk[JOIN]
    else:
        files[OLD_LINES] = disk[LINES]
        files[OLD_JOIN] = _old_f116_join(disk[JOIN])
    return files


def _integration_files() -> dict[str, str]:
    """feature/v0.2.0 alone, through 220 (test server 2's history)."""
    return {n: b for n, b in _on_disk().items() if n not in F116_FILES}


def _db_from_history(tmp_path: Path, name: str, files: dict[str, str]) -> str:
    from sqloader import DatabaseMigrator, SQLiteWrapper

    history_dir = tmp_path / f"{name}_migrations"
    history_dir.mkdir()
    for filename, body in files.items():
        (history_dir / filename).write_text(body, encoding="utf-8")
    db_path = str(tmp_path / f"{name}.db")
    DatabaseMigrator(SQLiteWrapper(db_name=db_path), str(history_dir), True)
    return db_path


def _boot(db_path: str, migrations_dir: Path = SQLITE_DIR) -> list[tuple[str, str]]:
    """config.run_migrations: build the migrator, repair renamed names, then apply what is pending."""
    from migration_rename_repair import reconcile_renamed_migrations
    from sqloader import DatabaseMigrator, SQLiteWrapper

    db = SQLiteWrapper(db_name=db_path)
    migrator = DatabaseMigrator(db, str(migrations_dir), False)
    pairs = reconcile_renamed_migrations(db, str(migrations_dir))
    migrator.apply_migrations()
    return pairs


def _insert_node(conn, node_key: str, node_type: str, *, ordinal: int, revision_no: int | None = None) -> None:
    doc_type = "T" if node_type == "document" else None
    if revision_no is None:
        conn.execute(
            "INSERT INTO graph_draft_nodes (group_id, node_key, ordinal, node_type, doc_type, label) "
            "VALUES ('g1', ?, ?, ?, ?, ?)",
            (node_key, ordinal, node_type, doc_type, node_key),
        )
    else:
        conn.execute(
            "INSERT INTO graph_revision_nodes (group_id, revision_no, node_key, ordinal, node_type, doc_type, label) "
            "VALUES ('g1', ?, ?, ?, ?, ?, ?)",
            (revision_no, node_key, ordinal, node_type, doc_type, node_key),
        )


def _seed(db_path: str, types: tuple[str, ...]) -> None:
    conn = sqlite3.connect(db_path)
    try:
        for i, node_type in enumerate(types):
            _insert_node(conn, f"d-{node_type}", node_type, ordinal=i)
            _insert_node(conn, f"r-{node_type}", node_type, ordinal=i, revision_no=1)
            _insert_node(conn, f"r2-{node_type}", node_type, ordinal=i, revision_no=2)
        conn.commit()
    finally:
        conn.close()


def _nodes(db_path: str) -> dict[tuple[str, int, str], str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = {("draft", 0, k): t for k, t in conn.execute("SELECT node_key, node_type FROM graph_draft_nodes")}
        rows.update(
            {("revision", r, k): t
             for r, k, t in conn.execute("SELECT revision_no, node_key, node_type FROM graph_revision_nodes")}
        )
        return rows
    finally:
        conn.close()


def _assert_full_list(db_path: str) -> None:
    """Both tables take every node type of both branches and still refuse an unknown one."""
    conn = sqlite3.connect(db_path)
    try:
        for i, node_type in enumerate(("exec", "join"), start=100):
            _insert_node(conn, f"probe-d-{node_type}", node_type, ordinal=i)
            _insert_node(conn, f"probe-r-{node_type}", node_type, ordinal=i, revision_no=9)
        with pytest.raises(sqlite3.IntegrityError):
            _insert_node(conn, "probe-bad", "nope", ordinal=200)
        conn.rollback()
        holds = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'graph_join_card_holds'"
        ).fetchone()[0]
        assert holds == 0, "223 이 보관 표를 지우지 않았다"
    finally:
        conn.close()


def _applied(db_path: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {r[0] for r in conn.execute("SELECT filename FROM migrations")}
    finally:
        conn.close()


def test_a_pre_merge_f116_db_with_join_cards_boots_and_keeps_them(tmp_path):
    db_path = _db_from_history(tmp_path, "f116", _pre_merge_f116_files())
    _seed(db_path, ("document", "gate", "custom", "join"))
    before = _nodes(db_path)
    assert sum(t == "join" for t in before.values()) == 3

    pairs = _boot(db_path)

    # The repair really does take 222 for the old 219: this is why 223 has to widen the CHECK itself.
    assert (OLD_JOIN, JOIN) in pairs and (OLD_LINES, LINES) in pairs
    assert _nodes(db_path) == before, "업그레이드 뒤 노드 행(특히 join)이 바뀌었다"
    assert {HOLD, INTEGRATION_ONLY[0], RESTORE} <= _applied(db_path)
    _assert_full_list(db_path)
    assert _boot(db_path) == [], "두 번째 부팅에서 또 이관했다"
    assert _nodes(db_path) == before


def test_a_db_that_booted_the_moved_names_before_the_merge_keeps_its_join_cards(tmp_path):
    db_path = _db_from_history(tmp_path, "f116_moved", _pre_merge_f116_files(new_names=True))
    _seed(db_path, ("document", "custom", "join"))
    before = _nodes(db_path)

    assert _boot(db_path) == []
    assert _nodes(db_path) == before
    _assert_full_list(db_path)


def test_an_integration_db_keeps_its_command_cards_and_takes_join(tmp_path):
    db_path = _db_from_history(tmp_path, "v020", _integration_files())
    _seed(db_path, ("document", "gate", "exec"))
    before = _nodes(db_path)

    assert _boot(db_path) == []
    assert {HOLD, LINES, JOIN, RESTORE} <= _applied(db_path)
    assert _nodes(db_path) == before
    _assert_full_list(db_path)


def test_a_fresh_db_takes_every_node_type(tmp_path):
    db_path = str(tmp_path / "fresh.db")
    _boot(db_path)
    _assert_full_list(db_path)


def test_without_the_hold_pair_a_pre_merge_f116_db_really_fails_on_216(tmp_path):
    """Negative control: the r2 file set (221/222 only) stops the boot on that database."""
    db_path = _db_from_history(tmp_path, "f116_r2", _pre_merge_f116_files())
    _seed(db_path, ("custom", "join"))
    r2_dir = tmp_path / "r2_migrations"
    r2_dir.mkdir()
    for name, body in _on_disk().items():
        if name not in (HOLD, RESTORE):
            (r2_dir / name).write_text(body, encoding="utf-8")

    with pytest.raises(Exception, match="216_graph_command_cards"):
        _boot(db_path, r2_dir)


@pytest.mark.parametrize("dialect", DIALECTS)
def test_every_dialect_holds_before_216_and_restores_after_222(dialect):
    names = sorted(p.name for p in (MIGRATIONS_DIR / dialect).glob("*.sql"))
    assert names.index(HOLD) < min(names.index(n) for n in names if n.startswith("216_"))
    assert names.index(JOIN) < names.index(RESTORE)
    restore = (MIGRATIONS_DIR / dialect / RESTORE).read_text(encoding="utf-8")
    hold = (MIGRATIONS_DIR / dialect / HOLD).read_text(encoding="utf-8")
    assert restore.count(FULL_LIST) == 2
    assert "SET node_type = 'join'" in restore and "DROP TABLE IF EXISTS graph_join_card_holds" in restore
    assert "SET node_type = 'custom' WHERE node_type = 'join'" in hold
