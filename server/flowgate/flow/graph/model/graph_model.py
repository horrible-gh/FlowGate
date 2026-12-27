"""Graph definition model ("Graph model", the plan) — pure data, storage-agnostic.

A Graph is the meaning half of a Flow's definition: nodes (what to do) and execution edges
(what comes next). Coordinates never live here (separation of semantics and appearance).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# The join card (requirement 3.3 / 3.4) — the only card that takes arrows from two or more lines. It has
# no document and hands no work out; its run merges the incoming line branches into its own line (``run.result.join``),
# and without git it waits for every line and hands their result documents to the next card.
JOIN_NODE_TYPE = "join"
# "exec" is the command card: a person registers commands on it and the server runs them when the card opens (no AI,
# no document).
COMMAND_NODE_TYPE = "exec"
# A subflow card stands on the main canvas for the cards inside it. Those cards are stored in the same definition and
# name the subflow card they belong to (``GraphNode.subflow_key``); ``model.subflow`` turns both into the run graph.
# The start and end cards are always inside and mark where the arrows of the subflow card go in and come out.
# None of the three has a document, an assignee or settings.
SUBFLOW_NODE_TYPE = "subflow"
SUBFLOW_START_NODE_TYPE = "subflow_start"
SUBFLOW_END_NODE_TYPE = "subflow_end"
SUBFLOW_FRAME_TYPES = (SUBFLOW_START_NODE_TYPE, SUBFLOW_END_NODE_TYPE)
SUBFLOW_NODE_TYPES = (SUBFLOW_NODE_TYPE, *SUBFLOW_FRAME_TYPES)
NODE_TYPES = ("document", "gate", "custom", COMMAND_NODE_TYPE, JOIN_NODE_TYPE, *SUBFLOW_NODE_TYPES)
# S3-5 / the Palette's document types and the root types.
PALETTE_DOC_TYPES = frozenset({"D", "P", "L", "DB", "N", "T", "TS"})
ROOT_DOC_TYPES = frozenset({"R", "B"})
# report types (AUTO_REPORT_MAP values).
REPORT_DOC_TYPES = frozenset({"NR", "TR", "TR2", "TSR"})
# a Custom card (palette [+], whatever Palette category it was added to) is a plain
# document card like Investigation · Work — its lines are a work instruction and its report (card_documents.slots
# CUSTOM_DOC_TYPES T / TR), so its run hands it out and binds its result as the work instruction (T).
CUSTOM_RUN_DOC_TYPE = "T"
# The palette ids of the work (T) cards the server itself makes for source changes no card made: a chat's work, and a
# pull of the upstream branch. The id tells such a card everywhere; a copy of one is a plain work card with its plain id.
CHAT_WORK_PALETTE_ID = "chat_work"
BASE_PULL_PALETTE_ID = "base_pull"
SOURCE_CARD_PALETTE_IDS = (CHAT_WORK_PALETTE_ID, BASE_PULL_PALETTE_ID)

NODE_KEY_PREFIX = "gn_"
EDGE_ID_PREFIX = "ge_"
CLIENT_KEY_PREFIX = "tmp_"
NODE_KEY_MAX_LEN = 120
LABEL_MAX_LEN = 200
PALETTE_ITEM_ID_MAX_LEN = 128
DRAFT_NODES_MAX = 300
DRAFT_EDGES_MAX = 600


@dataclass(frozen=True)
class GraphNode:
    key: str
    node_type: str
    doc_type: Optional[str]
    label: str
    palette_item_id: Optional[str] = None
    assignee_kind: Optional[str] = None
    assignee_user_id: Optional[str] = None
    assignee_provider_id: Optional[str] = None
    subflow_key: Optional[str] = None               # the subflow card this card is inside of; None on the main canvas

    def assignee(self) -> Optional[dict]:
        if self.assignee_kind is None:
            return None
        return {"kind": self.assignee_kind, "provider_id": self.assignee_provider_id, "user_id": self.assignee_user_id}

    def as_wire(self) -> dict:
        """node shape; ``subflow_key`` only on a card inside a subflow."""
        wire = {
            "node_key": self.key,
            "node_type": self.node_type,
            "doc_type": self.doc_type,
            "palette_item_id": self.palette_item_id,
            "label": self.label,
            "assignee": self.assignee(),
        }
        if self.subflow_key is not None:
            wire["subflow_key"] = self.subflow_key
        return wire


@dataclass(frozen=True)
class GraphEdge:
    edge_id: str
    source: str
    target: str
    condition: Any = None

    def as_wire(self) -> dict:
        return {"edge_id": self.edge_id, "source": self.source, "target": self.target, "condition": self.condition}


@dataclass(frozen=True)
class Graph:
    nodes: tuple = field(default_factory=tuple)     # tuple[GraphNode, ...] in stored order
    edges: tuple = field(default_factory=tuple)     # tuple[GraphEdge, ...] in stored order

    def node(self, key: str) -> Optional[GraphNode]:
        for n in self.nodes:
            if n.key == key:
                return n
        return None

    def node_keys(self) -> list[str]:
        return [n.key for n in self.nodes]

    def live_edges(self) -> list[GraphEdge]:
        """Edges whose two ends are nodes of this Graph (``E``)."""
        keys = set(self.node_keys())
        return [e for e in self.edges if e.source in keys and e.target in keys]

    def in_degree(self) -> dict[str, int]:
        deg = {n.key: 0 for n in self.nodes}
        for e in self.live_edges():
            deg[e.target] += 1
        return deg

    def start_keys(self) -> list[str]:
        """Nodes with no incoming edge (start nodes), in stored order."""
        deg = self.in_degree()
        return [n.key for n in self.nodes if deg[n.key] == 0]


def run_doc_type(node_type: Optional[str], doc_type: Optional[str]) -> Optional[str]:
    """The document type a node's run writes and binds: a document node's own, a Custom card's work
    instruction, else None (a gate hands nothing out)."""
    if node_type == "custom":
        return CUSTOM_RUN_DOC_TYPE
    return doc_type if node_type == "document" else None


def node_kind(node: GraphNode, kind_for_type) -> str:
    """document -> kind of its doc_type, gate -> approval, join and the subflow kinds -> themselves, custom -> its
    Palette id."""
    if node.node_type == "document":
        return kind_for_type(node.doc_type)
    if node.node_type == "gate":
        return "approval"
    if node.node_type == JOIN_NODE_TYPE:
        return "join"
    if node.node_type == COMMAND_NODE_TYPE:
        return "exec"
    if node.node_type in SUBFLOW_NODE_TYPES:
        return node.node_type
    return node.palette_item_id or "unknown"
