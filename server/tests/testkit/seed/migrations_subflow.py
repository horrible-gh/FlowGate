"""Graph rows for the upgrade that adds the subflow cards: a Flow with a draft and two revisions, cards and arrows."""
from __future__ import annotations

GROUP = "g1"
PROJECT = "p1"
USER = "u1"
STAMP = "2026-01-01T00:00:00.000Z"
EARLIER_TYPES = ("document", "gate", "custom", "exec", "join")
SUBFLOW_TYPES = ("subflow", "subflow_start", "subflow_end")
TABLES = ("graph_draft_nodes", "graph_draft_edges", "graph_revision_nodes", "graph_revision_edges")


def add_card(scratch, node_key: str, node_type: str, ordinal: int, revision_no: "int | None" = None) -> None:
    """One card of the draft, or of the revision ``revision_no``."""
    values = [node_key, ordinal, node_type, "T" if node_type == "document" else None, f"Card {node_key}"]
    if revision_no is None:
        scratch.execute("INSERT INTO graph_draft_nodes (group_id, node_key, ordinal, node_type, doc_type, label) "
                        "VALUES (?, ?, ?, ?, ?, ?)", [GROUP, *values])
    else:
        scratch.execute("INSERT INTO graph_revision_nodes (group_id, revision_no, node_key, ordinal, node_type, "
                        "doc_type, label) VALUES (?, ?, ?, ?, ?, ?, ?)", [GROUP, revision_no, *values])


def _add_arrow(scratch, ordinal: int, source: str, target: str, revision_no: "int | None" = None) -> None:
    values = [f"e{ordinal}", ordinal, source, target]
    if revision_no is None:
        scratch.execute("INSERT INTO graph_draft_edges (group_id, edge_id, ordinal, source_node_key, target_node_key) "
                        "VALUES (?, ?, ?, ?, ?)", [GROUP, *values])
    else:
        scratch.execute("INSERT INTO graph_revision_edges (group_id, revision_no, edge_id, ordinal, source_node_key, "
                        "target_node_key) VALUES (?, ?, ?, ?, ?, ?)", [GROUP, revision_no, *values])


def seed_definition(scratch) -> None:
    """A draft and two revisions, each a line of one card per earlier node type."""
    scratch.add_project(PROJECT)
    scratch.add_group(PROJECT, GROUP, "OPEN")
    scratch.add_user(USER)
    scratch.execute("INSERT INTO graph_drafts (group_id, draft_version, created_at, updated_at) VALUES (?, 1, ?, ?)",
                    [GROUP, STAMP, STAMP])
    for number in (1, 2):
        scratch.execute("INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, confirmed_at) "
                        "VALUES (?, ?, 1, ?)", [GROUP, number, STAMP])
    for revision_no in (None, 1, 2):
        for ordinal, node_type in enumerate(EARLIER_TYPES):
            add_card(scratch, node_type, node_type, ordinal, revision_no)
        for ordinal, (source, target) in enumerate(zip(EARLIER_TYPES, EARLIER_TYPES[1:])):
            _add_arrow(scratch, ordinal, source, target, revision_no)


def rows(scratch) -> dict[str, list[tuple]]:
    """Every row of the four definition tables, in a fixed order."""
    return {table: sorted((tuple(sorted(row.items())) for row in scratch.query(f"SELECT * FROM {table}")), key=repr)
            for table in TABLES}


def put_inside(scratch, node_key: str, subflow_key: str, revision_no: "int | None" = None) -> None:
    if revision_no is None:
        scratch.execute("INSERT INTO graph_draft_subflow_members (group_id, node_key, subflow_key) VALUES (?, ?, ?)",
                        [GROUP, node_key, subflow_key])
    else:
        scratch.execute("INSERT INTO graph_revision_subflow_members (group_id, revision_no, node_key, subflow_key) "
                        "VALUES (?, ?, ?, ?)", [GROUP, revision_no, node_key, subflow_key])


def look_inside(scratch, subflow_key: str, zoom: float) -> None:
    scratch.execute("INSERT INTO graph_subflow_viewports (group_id, user_id, subflow_key, x, y, zoom, updated_at) "
                    "VALUES (?, ?, ?, 0, 0, ?, ?)", [GROUP, USER, subflow_key, zoom, STAMP])


def members(scratch) -> int:
    """How many cards are inside a subflow, over the draft and the revisions."""
    return sum(len(scratch.query(f"SELECT node_key FROM graph_{owner}_subflow_members"))
               for owner in ("draft", "revision"))


def delete_flow(scratch) -> None:
    scratch.execute("DELETE FROM groups WHERE group_id = ?", [GROUP])
