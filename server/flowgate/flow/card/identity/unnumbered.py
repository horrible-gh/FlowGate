"""The cards of a Flow that take no card number: the start and end card of a subflow.

They only mark where a subflow begins and ends, so no id ever names them. Read from the Graph tables directly, as
``card_numbers`` does: nothing here imports the Graph package.
"""
from __future__ import annotations

from flowgate.infra.db.connection import get_store

NODE_TYPES = ("subflow_start", "subflow_end")


def keys(flow_id: str) -> set[str]:
    """Their node keys, over the Flow's confirmed revisions and its draft."""
    store = get_store()
    found: set[str] = set()
    for table in ("graph_revision_nodes", "graph_draft_nodes"):
        if store.table_exists(table):
            found |= {r["node_key"] for r in store._fetch_all(
                f"SELECT DISTINCT node_key FROM {table} WHERE group_id = ? AND node_type IN (?, ?)",
                [flow_id, *NODE_TYPES]) or []}
    return found
