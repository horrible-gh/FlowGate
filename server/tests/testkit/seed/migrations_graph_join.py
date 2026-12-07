"""Database histories and rows for the graph join-card upgrade (215a hold, 221/222 files, 223 restore).

A database that ran the join-card Flow before it was merged with the command-card files holds the
files under their old names; the boot rename repair then takes 221/222 for them. These helpers build
those histories as folders of migration files for the product's migrator.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from testkit.seed import migrations as migration_seed

HOLD = "215a_graph_join_hold.sql"
LINES = "221_graph_lines.sql"
JOIN = "222_graph_join_card.sql"
RESTORE = "223_graph_join_card_restore.sql"
OLD_LINES = "218_graph_lines.sql"
OLD_JOIN = "219_graph_join_card.sql"
COMMAND_CARDS = "216_graph_command_cards.sql"
LAST_INTEGRATION_FILE = "220_user_policy_sections.sql"

FULL_LIST = "('document', 'gate', 'custom', 'exec', 'join')"
OLD_LIST = "('document', 'gate', 'custom', 'join')"
FOREIGN_KEYS_OFF = "PRAGMA foreign_keys = OFF"


def _text(name: str) -> str:
    return (migration_seed.MIGRATIONS_ROOT / "sqlite" / name).read_text(encoding="utf-8")


def _folder(workdir: Path, label: str) -> Path:
    target = Path(workdir) / label
    target.mkdir()
    return target


def pre_merge_history(workdir: Path, *, moved_names: bool = False) -> Path:
    """The files a join-card database has applied: everything before 215a, then lines and join cards.

    ``moved_names=False``: the files carry their old names (218 / 219) and the join file's CHECK has no
    ``exec``. ``moved_names=True``: a database that booted after the move to 221 / 222.
    """
    target = _folder(workdir, "history-moved" if moved_names else "history-pre-merge")
    for path in migration_seed.migration_files("sqlite"):
        if path.name < HOLD:
            shutil.copyfile(path, target / path.name)
    join_body = _text(JOIN)
    if moved_names:
        (target / LINES).write_text(_text(LINES), encoding="utf-8")
        (target / JOIN).write_text(join_body, encoding="utf-8")
    else:
        assert join_body.count(FULL_LIST) == 2, f"{JOIN} no longer carries the node type list twice"
        (target / OLD_LINES).write_text(_text(LINES), encoding="utf-8")
        (target / OLD_JOIN).write_text(join_body.replace(FULL_LIST, OLD_LIST), encoding="utf-8")
    return target


def command_card_history(workdir: Path) -> Path:
    """The files of a database that has the command-card files but none of the join-card files."""
    target = _folder(workdir, "history-command-cards")
    for path in migration_seed.migration_files("sqlite"):
        if path.name <= LAST_INTEGRATION_FILE and path.name != HOLD:
            shutil.copyfile(path, target / path.name)
    return target


def _without_foreign_keys(scratch) -> None:
    """The probe rows have no parent Flow: only the node type rules are under test."""
    scratch.execute(FOREIGN_KEYS_OFF)


def _add_node(scratch, node_key: str, node_type: str, ordinal: int, revision_no: "int | None") -> None:
    doc_type = "T" if node_type == "document" else None
    if revision_no is None:
        scratch.execute("INSERT INTO graph_draft_nodes (group_id, node_key, ordinal, node_type, doc_type, label) "
                        "VALUES (?, ?, ?, ?, ?, ?)", ["g1", node_key, ordinal, node_type, doc_type, node_key])
    else:
        scratch.execute("INSERT INTO graph_revision_nodes (group_id, revision_no, node_key, ordinal, node_type, "
                        "doc_type, label) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        ["g1", revision_no, node_key, ordinal, node_type, doc_type, node_key])


def seed_nodes(scratch, node_types) -> None:
    """One draft node and two revision nodes of every type in ``node_types``."""
    _without_foreign_keys(scratch)
    for ordinal, node_type in enumerate(node_types):
        _add_node(scratch, f"d-{node_type}", node_type, ordinal, None)
        _add_node(scratch, f"r-{node_type}", node_type, ordinal, 1)
        _add_node(scratch, f"r2-{node_type}", node_type, ordinal, 2)


def nodes(scratch) -> dict:
    """``{(table, revision_no, node_key): node_type}`` of the draft and revision node tables."""
    rows = {("draft", 0, row["node_key"]): row["node_type"]
            for row in scratch.query("SELECT node_key, node_type FROM graph_draft_nodes")}
    rows.update({("revision", row["revision_no"], row["node_key"]): row["node_type"]
                 for row in scratch.query("SELECT revision_no, node_key, node_type FROM graph_revision_nodes")})
    return rows


def accepts_node_type(scratch, node_type: str) -> bool:
    """Whether both node tables take a node of this type (the probe rows stay in the database)."""
    _without_foreign_keys(scratch)
    ordinal = 100 + len(nodes(scratch))
    try:
        _add_node(scratch, f"probe-d-{node_type}", node_type, ordinal, None)
        _add_node(scratch, f"probe-r-{node_type}", node_type, ordinal, 9)
    except scratch.rejection:
        return False
    return True


def hold_table_exists(scratch) -> bool:
    return "graph_join_card_holds" in scratch.schema()["tables"]
