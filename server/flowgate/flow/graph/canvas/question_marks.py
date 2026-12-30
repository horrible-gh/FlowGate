"""The questions the cards of a Flow's canvas show by their [Q] mark, for the open-question list
(``ai_run_ports.CARD_QUESTIONS``): the list and the canvas answer from one judgment, ``service_read.asked_items``,
for the same run, ``canvas.shown_run``."""
from __future__ import annotations

from flowgate.flow.graph.canvas import canvas
from flowgate.flow.graph.store import definition_store


def shown_items(flow_id: str, waiting: dict[int, str]) -> set[int]:
    """The ids among ``waiting`` (``{item_id: doc_id}``) a card shows. None while the canvas shows no run: its cards
    carry no mark then."""
    from flowgate.flow.graph.engine.run import service_read  # noqa: PLC0415 — the run service reads the canvas
    run = canvas.shown_run(flow_id, definition_store.latest_revision_no(flow_id))
    if run is None:
        return set()
    asked = service_read.asked_items(run["run_id"], flow_id, waiting)
    return {item_id for items in asked.values() for item_id in items if item_id in waiting}
