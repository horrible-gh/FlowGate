"""Arrows that only stand in for deleted cards: A -> B -> C with B deleted becomes A -> C.

``paths`` finds every way ``source`` reached ``target`` through deleted cards alone, in the definition the cards were
deleted from. An arrow with no such path is an ordinary new arrow. Pure: no store, no run."""
from __future__ import annotations

from typing import Iterable, NamedTuple, Optional


class Path(NamedTuple):
    first_edge_id: Optional[str]    # the arrow that left the source
    via: str                        # the deleted card it entered
    condition: Optional[str]        # the first condition on the way, None when it has none


def paths(edges: Iterable[dict], gone, source: str, target: str) -> list[Path]:
    """The paths of ``edges`` from ``source`` to ``target`` that run through at least one card of ``gone`` and through
    no other card."""
    if not gone or source in gone or target in gone:
        return []
    nexts: dict = {}
    for e in edges:
        nexts.setdefault(e["source"], []).append(e)
    found: list[Path] = []

    def walk(key: str, first: Optional[dict], condition, seen: frozenset) -> None:
        for e in nexts.get(key, ()):
            step = condition if condition is not None else e.get("condition")
            nxt = e["target"]
            if nxt == target and first is not None:
                found.append(Path(first.get("edge_id"), first["target"], step))
            elif nxt in gone and nxt not in seen:
                walk(nxt, first or e, step, seen | {nxt})

    walk(source, None, None, frozenset())
    return found


def stands_in(edges: Iterable[dict], gone, arrow: dict) -> bool:
    """The arrow (``source``, ``target``, ``condition``) replaces a path through deleted cards as that path was."""
    return arrow.get("condition") in [p.condition for p in paths(edges, gone, arrow["source"], arrow["target"])]
