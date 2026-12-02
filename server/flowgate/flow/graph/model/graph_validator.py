"""Graph structure validator (graph validator, the earlier implementation, the plan S3-5 issue table).

Every problem is reported at once, ordered by the earlier implementation A structure whose execution rule is
still undecided is neither allowed nor forbidden: it is reported as ``rule_undecided``
with the question it waits on, which only blocks confirmation. Messages are added by the API
layer (locale); issues here carry codes and keys only.

flowgate.v02.0053 T#8: a Custom card (``custom`` node) is a plain document card like 조사 · 작업, not a
structure with an undecided rule: it is checked like any document node and never reported as
``rule_undecided/custom_node``. A gate keeps waiting on Q-11.

the pre-run validation decided there (``flowgate.flow.graph.validation``: an isolated node and a
path not starting from a root node are no error but left out of a run, a left-out path joining the run path and
a cycle are refused) composes the pieces of this module — ``well_formed_issues``, ``reachable``,
``strongly_connected``, ``structural_issues`` with its own start nodes and without the cycle occurrence,
``order`` — and runs in place of ``validate_graph`` through ``services.graph_validation_ports``.
``validate_graph`` here is unchanged: what a draft got before 0061, and what it gets with nothing registered.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from flowgate.flow.graph.model.graph_model import (
    JOIN_NODE_TYPE,
    PALETTE_DOC_TYPES,
    REPORT_DOC_TYPES,
    ROOT_DOC_TYPES,
    Graph,
)
from flowgate.flow.graph.model.policies import UNDECIDED

_CODE_RANK = [
    "empty_graph", "dangling_edge", "duplicate_edge", "unreachable_node", "excluded_path_join", "cycle",
    "rule_undecided/multiple_start", "rule_undecided/branch", "rule_undecided/edge_condition",
    "rule_undecided/join", "rule_undecided/report_pair", "rule_undecided/cycle",
    "rule_undecided/gate_node", "rule_undecided/join_node", "rule_undecided/non_palette_doc_type",
]


def issue(code: str, node_keys=(), edge_ids=(), rule_ref: Optional[str] = None,
          structure: Optional[str] = None, **extra) -> dict:
    return {
        "code": code, "severity": "error", "rule_ref": rule_ref, "structure": structure,
        "node_keys": list(node_keys), "edge_ids": list(edge_ids), "message": None, **extra,
    }


def _rank(item: dict) -> int:
    key = item["code"] if item["code"] != "rule_undecided" else f"rule_undecided/{item['structure']}"
    return _CODE_RANK.index(key) if key in _CODE_RANK else len(_CODE_RANK)


def order(issues: list[dict]) -> list[dict]:
    """issues naming nodes by (min node key, code rank), then edge-only issues."""
    with_nodes = [i for i in issues if i["node_keys"]]
    edge_only = [i for i in issues if not i["node_keys"]]
    with_nodes.sort(key=lambda i: (min(i["node_keys"]), _rank(i)))
    edge_only.sort(key=lambda i: (min(i["edge_ids"]) if i["edge_ids"] else "", _rank(i)))
    return with_nodes + edge_only


def reachable(starts: list[str], adjacency: Mapping[str, list[str]]) -> set[str]:
    """The nodes reachable from ``starts`` along ``adjacency`` (``source -> [target]``), ``starts`` included."""
    seen = set(starts)
    stack = list(starts)
    while stack:
        for nxt in adjacency.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def strongly_connected(keys: list[str], adjacency: Mapping[str, list[str]]) -> list[list[str]]:
    """Tarjan's SCC, iterative (no recursion limit on long chains)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0
    for root in keys:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            node, i = work.pop()
            if i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            succ = adjacency.get(node, [])
            if i < len(succ):
                work.append((node, i + 1))
                nxt = succ[i]
                if nxt not in index:
                    work.append((nxt, 0))
                elif nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
                continue
            if work and work[-1][0] != node:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    top = stack.pop()
                    on_stack.discard(top)
                    comp.append(top)
                    if top == node:
                        break
                out.append(sorted(comp))
    return out


def structural_issues(g: Graph, policies: Mapping[str, Any], starts: Optional[list[str]] = None,
                      cycle: bool = True) -> list[dict]:
    """The structures a policy slot governs, each put to its slot (``rule_undecided`` while the slot is), and the
    non-Palette document types.

    ``starts``: the start nodes the ``multiple_start`` occurrence counts (default: every node without an incoming
    edge, the earlier implementation). ``cycle``: whether a cycle is an occurrence of ``rejection_path`` (Q-6); a caller that
    refuses cycles on its own passes False.
    """
    edges = g.live_edges()
    out_edges: dict[str, list] = {k: [] for k in g.node_keys()}
    in_edges: dict[str, list] = {k: [] for k in g.node_keys()}
    for e in edges:
        out_edges[e.source].append(e)
        in_edges[e.target].append(e)
    starts = g.start_keys() if starts is None else list(starts)
    occurrences: list[tuple[str, str, str, list[str], list[str]]] = []
    if len(starts) >= 2:
        occurrences.append(("multiple_start", "Q-1", "start_node", sorted(starts), []))
    for n in g.nodes:
        if len(out_edges[n.key]) >= 2:
            occurrences.append(("branch", "Q-2", "edge_condition", [n.key], sorted(e.edge_id for e in out_edges[n.key])))
    for e in edges:
        if e.condition is not None:
            occurrences.append(("edge_condition", "Q-2", "edge_condition", [], [e.edge_id]))
    for n in g.nodes:
        if len(in_edges[n.key]) >= 2:
            occurrences.append(("join", "Q-4", "join", [n.key], sorted(e.edge_id for e in in_edges[n.key])))
    for n in g.nodes:
        if n.node_type == "document" and n.doc_type in REPORT_DOC_TYPES:
            occurrences.append(("report_pair", "Q-5", "report_pair", [n.key], []))
    if cycle:
        adjacency = {k: [e.target for e in out_edges[k]] for k in g.node_keys()}
        for comp in strongly_connected(g.node_keys(), adjacency):
            members = set(comp)
            inside = sorted(e.edge_id for e in edges if e.source in members and e.target in members)
            if len(comp) >= 2 or inside:
                occurrences.append(("cycle", "Q-6", "rejection_path", comp, inside))
    for n in g.nodes:
        if n.node_type == "gate":
            occurrences.append(("gate_node", "Q-11", "gate_node", [n.key], []))
    issues: list[dict] = []
    for structure, ref, policy_key, node_keys, edge_ids in occurrences:
        policy = policies.get(policy_key, UNDECIDED)
        if policy == UNDECIDED:
            issues.append(issue("rule_undecided", node_keys, edge_ids, rule_ref=ref, structure=structure))
        elif hasattr(policy, "validate"):
            issues.extend(policy.validate(g, {"structure": structure, "node_keys": node_keys, "edge_ids": edge_ids}))
    # F116-2: a join card (requirement 3.3) is defined in the model, but its run (merging lines) is F116-4's: until
    # then it is a structure whose execution rule is undecided and only holds the confirmation.
    for n in g.nodes:
        if n.node_type == JOIN_NODE_TYPE:
            issues.append(issue("rule_undecided", [n.key], [], rule_ref="F116-4", structure="join_node"))
    allowed = PALETTE_DOC_TYPES | ROOT_DOC_TYPES | REPORT_DOC_TYPES
    for n in g.nodes:
        if n.node_type == "document" and n.doc_type not in allowed:
            issues.append(issue("rule_undecided", [n.key], [], rule_ref="L", structure="non_palette_doc_type"))
    return issues


def well_formed_issues(g: Graph) -> list[dict]:
    """``E``: an edge with an end that is no node of the graph, two edges between the same two nodes."""
    issues: list[dict] = []
    keys = set(g.node_keys())
    for e in g.edges:
        if e.source not in keys or e.target not in keys:
            issues.append(issue("dangling_edge", [], [e.edge_id]))
    pairs: dict[tuple[str, str], list[str]] = {}
    for e in g.live_edges():
        pairs.setdefault((e.source, e.target), []).append(e.edge_id)
    for (s, t), ids in pairs.items():
        if len(ids) >= 2:
            issues.append(issue("duplicate_edge", sorted({s, t}), sorted(ids)))
    return issues


def validate_graph(g: Graph, policies: Mapping[str, Any]) -> list[dict]:
    """Root binding issues are appended by the caller after ``order``."""
    if not g.nodes:
        return [issue("empty_graph")]
    issues = well_formed_issues(g)
    adjacency: dict[str, list[str]] = {}
    for e in g.live_edges():
        adjacency.setdefault(e.source, []).append(e.target)
    reach = reachable(g.start_keys(), adjacency)
    for n in g.nodes:
        if n.key not in reach:
            issues.append(issue("unreachable_node", [n.key], []))
    issues.extend(structural_issues(g, policies))
    return order(issues)
