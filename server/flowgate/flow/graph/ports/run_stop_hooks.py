"""Optional run-stop port (F95): a Graph run stopped working, told after its transaction commits.

``settle.settle_run`` calls :func:`stopped` when a running run goes idle (and when an idle run's ``gate_publish``
wait ends with another reason). The chat that started the run registers a handler (``interaction.chat.runtime.
card_followup``) and calls itself again. No handler: nothing happens. A handler that raises is logged and never
reaches the settlement.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

_handler = None


def register(handler) -> None:
    global _handler
    _handler = handler


def stopped(flow_id: str, run_id: str, reason: str) -> None:
    """Queue the handler for after the current transaction commits (inline when there is none)."""
    if _handler is None or not flow_id or not run_id:
        return
    handler = _handler

    def call() -> None:
        try:
            handler(flow_id, run_id, reason)
        except Exception as exc:  # noqa: BLE001 -- best effort, never the settlement's failure
            log.warning("run stop hook failed flow=%s run=%s exception_type=%s", flow_id, run_id, type(exc).__name__)

    from flowgate.infra.db.connection import after_commit
    if not after_commit(call):
        call()
