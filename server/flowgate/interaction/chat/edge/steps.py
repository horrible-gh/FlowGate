"""Which steps before the work a Flow still misses: the requirement, the investigation, the design.

The requirement is there when the document of the Flow's start card has a body. The investigation and the design are
there when a card of that step is done in the Flow's current run and not discarded, the cards inside a subflow
included. A Flow whose cards were never confirmed (and one that runs the earlier sequence) is judged by its approved
documents that belong to no card; a Flow with confirmed cards also counts such documents made before its cards were
confirmed. A card that is only placed counts for nothing.

What cannot be judged raises ``StepsUndecided``: an empty list always means that no step is missing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from flowgate.flow.card.documents import document_access, lines, slots
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.model.canvas_mapping import document_state
from flowgate.flow.graph.model.root_binding import resolve_root
from flowgate.flow.graph.run import discard
from flowgate.flow.graph.store import assignment_store, definition_store, run_store

REQUIREMENT, INVESTIGATION, DESIGN = "requirement", "investigation", "design"
STEPS = (REQUIREMENT, INVESTIGATION, DESIGN)
_DESIGN_TYPES = ("D", "P", "L", "DB")
CARD_STEP = {"N": INVESTIGATION, **dict.fromkeys(_DESIGN_TYPES, DESIGN)}
# N is the instruction of an investigation; its result is the NR.
DOCUMENT_STEP = {"NR": INVESTIGATION, **dict.fromkeys(_DESIGN_TYPES, DESIGN)}
_NO_FILE = "file_path_missing"      # the document has no body file yet


class StepsUndecided(Exception):
    """The steps of the Flow cannot be judged."""


def missing_steps(flow_id: Optional[str]) -> list[str]:
    """The missing steps of the Flow in their order, ``[]`` when none is; ``StepsUndecided`` when it cannot tell."""
    if not flow_id:
        raise StepsUndecided("no Flow")
    try:
        present = _present_steps(flow_id)
    except StepsUndecided:
        raise
    except Exception as exc:  # noqa: BLE001 -- a failed read is never "nothing is missing"
        raise StepsUndecided(f"{type(exc).__name__}: {exc}") from exc
    return [step for step in STEPS if step not in present]


def _present_steps(flow_id: str) -> set[str]:
    owner = read_ownership(flow_id)
    if owner.state == "conflict":
        raise StepsUndecided("the Flow has both a card definition and an earlier sequence")
    docs = {doc["doc_id"]: doc for doc in document_access.flow_documents(flow_id) if doc.get("doc_id")}
    present = {REQUIREMENT} if _requirement_written(flow_id, docs) else set()
    if owner.state == "graph":
        present |= _done_card_steps(flow_id)
        present |= _document_steps(flow_id, docs, before=_moment(owner.assignment["assigned_at"]))
    else:
        present |= _document_steps(flow_id, docs)
    return present


def _requirement_written(flow_id: str, docs: dict[str, dict]) -> bool:
    doc = _start_document(flow_id, docs)
    if doc is None:
        return False
    written, state = document_access.line_body_facts(doc)
    if not written and state not in ("readable", _NO_FILE):
        raise StepsUndecided(f"the body of the start document cannot be read ({state})")
    return written


def _start_document(flow_id: str, docs: dict[str, dict]) -> Optional[dict]:
    """The document of the start card, else the Flow's start document (R / B); None when there is neither."""
    binding = assignment_store.root_binding(flow_id)
    if binding is not None:
        bound = document_access.live_end(flow_id, docs.get(binding["doc_id"]), docs)[0]
        if bound is not None:
            return bound
    shown = {}
    for node in _definition_nodes(flow_id):
        if node.get("node_type") == "document" and node.get("doc_type") in slots.ROOT_TYPES:
            line = lines.line_document(flow_id, node["node_key"], slots.REQUIREMENT, node["node_type"], node["doc_type"])
            doc = (line or {}).get("document")
            if doc is not None:
                shown[doc["doc_id"]] = doc
    if len(shown) > 1:
        raise StepsUndecided("the Flow has several start cards")
    if shown:
        return next(iter(shown.values()))
    status, roots = resolve_root([doc for doc in docs.values() if document_access.is_alive(doc, flow_id)])
    if status == "ambiguous":
        raise StepsUndecided("the Flow has several start documents")
    return roots[0] if roots else None


def _definition_nodes(flow_id: str) -> list[dict]:
    record = definition_store.draft(flow_id)
    if record is None:
        latest = definition_store.latest_revision_no(flow_id)
        record = definition_store.revision(flow_id, latest) if latest is not None else None
    return list((record or {}).get("nodes") or [])


def _done_card_steps(flow_id: str) -> set[str]:
    run = run_store.current_run(flow_id)
    if run is None:
        return set()
    revision = definition_store.run_revision(flow_id, run["revision_no"])
    if revision is None:
        raise StepsUndecided("the definition of the current run is gone")
    done = {row["node_key"] for row in run_store.node_runs(run["run_id"]) if row["status"] == "done"}
    done -= discard.discarded(flow_id)
    return {CARD_STEP[node["doc_type"]] for node in revision["nodes"]
            if node["node_key"] in done and node.get("doc_type") in CARD_STEP}


def _document_steps(flow_id: str, docs: dict[str, dict], before: Optional[datetime] = None) -> set[str]:
    """The steps of the approved documents that belong to no card (``before``: made earlier than that moment)."""
    inside_cards = lines.CardView(flow_id, docs).hidden_doc_ids
    found = set()
    for doc_id, doc in docs.items():
        doc_type = str(doc.get("type_code") or "").upper()
        if (doc_type in DOCUMENT_STEP and doc_id not in inside_cards and document_access.is_alive(doc, flow_id)
                and document_state(doc.get("doc_review_status"), doc_type) == "done"
                and (before is None or (doc.get("created_at") and _moment(doc["created_at"]) < before))):
            found.add(DOCUMENT_STEP[doc_type])
    return found


def _moment(stamp: str) -> datetime:
    """A stored time as a moment: the tables keep local times with their offset and UTC times side by side."""
    moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
