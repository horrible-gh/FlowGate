"""Which cards the AI canvas and context reads send as a summary: a finished card the AI no longer works on.

One judgement for both reads, on a ``service._canvas_raw`` row and that read's run block. Anything not certain is no
summary: a value the judgement needs that is absent or not of its form sends the card in full as before. The card
detail read still answers every card in full.
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.graph.read import deletable

SETTLED_INTEGRATION = (None, "none", "integrated")


def _no(block: dict, key: str) -> bool:
    """``block[key]`` was read and is the bool False: an absent key or any other value is not known to be no."""
    return block.get(key) is False


def _null(block: dict, key: str) -> bool:
    """``block[key]`` is present and null: an absent key (no reader answered it) is unknown, not null."""
    return key in block and block[key] is None


def _settled(node_run: dict) -> bool:
    """The attempt's integration is read and settled: an explicit null (no integration), ``none`` or ``integrated``.
    An absent ``integration_status`` (no integration reader answered) is unknown."""
    if "integration_status" not in node_run:
        return False
    status = node_run["integration_status"]
    return (status is None or isinstance(status, str)) and status in SETTLED_INTEGRATION


def is_summary(row: dict, run: Optional[dict], discarded=frozenset(), held=frozenset()) -> bool:
    """A graph card done in the shown run: not a start card, not discarded or held, no question, wait or intervention,
    its integration settled, and neither open nor waiting to propagate in the run. Each of these is read, never
    assumed: an absent or ill-formed value answers False."""
    graph_node, node_run, key = row.get("graph_node"), row.get("node_run"), row.get("node_key")
    if not isinstance(graph_node, dict) or not isinstance(node_run, dict) or not isinstance(run, dict):
        return False
    if not isinstance(key, str) or not key:
        return False
    if row.get("state") != "done" or node_run.get("status") != "done":
        return False
    # the start card: ``graph_node.root_bound`` is always a bool on the row; ``canvas._project`` drops the node
    # run's own copy, so that one is checked only when present.
    doc_type = row.get("doc_type", False)
    if (not _no(graph_node, "root_bound") or node_run.get("root_bound", False) is not False
            or not (doc_type is None or isinstance(doc_type, str))
            or (doc_type or "").strip().upper() in deletable.ROOT_DOC_TYPES):
        return False
    if key in discarded or key in held or not _no(node_run, "discarded") or not _no(node_run, "hold"):
        return False
    if not _no(node_run, "question") or not _null(node_run, "wait_reason") or not _null(node_run, "intervention"):
        return False
    if not _settled(node_run):
        return False
    open_keys, pending_keys = run.get("open_node_keys"), run.get("pending_node_keys")
    if not isinstance(open_keys, list) or not isinstance(pending_keys, list):
        return False
    return key not in open_keys and key not in pending_keys
