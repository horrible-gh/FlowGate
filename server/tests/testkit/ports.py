"""The connections between server packages that the server makes when it starts.

Server packages reach each other through ports: at start, ``flowgate.app.lifecycle.run_all`` calls
each package's ``integration.register()``. Unconnected ports fail closed (a document cannot be
created, a graph draft cannot be saved). The test process does not run the start sequence, whose
other steps recover and sweep a real installation, so ``connect`` makes the same registrations by
calling the same functions in the same order.
"""
from __future__ import annotations

import importlib

# In the order of flowgate.app.lifecycle.run_all.
INTEGRATIONS = (
    "flowgate.interaction.chat.session.integration",
    "flowgate.flow.card.documents.integration",
    "flowgate.flow.card.document_edit.integration",
    "flowgate.flow.card.settings.integration",
    "flowgate.flow.card.completion.integration",
    "flowgate.flow.card.memos.integration",
    "flowgate.flow.graph.policies.integration",
    "flowgate.flow.graph.validation.integration",
    "flowgate.flow.graph.run.integration",
    "flowgate.flow.workplan.deploy.integration",
)
_connected = False


def connect() -> None:
    """Register every integration once per process. Needs a bound store (see ``testkit.db.store``)."""
    global _connected
    if _connected:
        return
    for name in INTEGRATIONS:
        importlib.import_module(name).register()
    _connected = True


def mark_installed() -> None:
    """Per database: the install mark the card completion registration writes at a server start."""
    from flowgate.flow.card.completion import repository

    repository.ensure_installed()
