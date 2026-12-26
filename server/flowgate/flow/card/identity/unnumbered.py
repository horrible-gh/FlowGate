"""The cards of a Flow that take no card number: the start and end card of a subflow.

They only mark where a subflow begins and ends, so no id ever names them. Read from the Graph tables directly, as
``card_numbers`` does: nothing here imports the Graph package.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

NODE_TYPES = ("subflow_start", "subflow_end")

_rn = tables.graph_revision_nodes.c
_dn = tables.graph_draft_nodes.c


def keys(flow_id: str) -> set[str]:
    """Their node keys, over the Flow's confirmed revisions and its draft."""
    store = get_store()
    rows: list[dict] = []
    if store.table_exists("graph_revision_nodes"):
        rows += store._fetch_all(
            sa.select(_rn.node_key).distinct().where(_rn.group_id == flow_id, _rn.node_type.in_(NODE_TYPES))) or []
    if store.table_exists("graph_draft_nodes"):
        rows += store._fetch_all(
            sa.select(_dn.node_key).distinct().where(_dn.group_id == flow_id, _dn.node_type.in_(NODE_TYPES))) or []
    return {r["node_key"] for r in rows}
