"""Registration of the Graph pre-run validation: how the Graph workflow gets its decided rules.

``flowgate.flow.graph.ports.graph_validation_ports`` defines the port; the composition root
(``startup.py``) calls :func:`register` once at startup. Registered, ``graph_service.check_draft`` (draft
validation and confirmation) validates with ``validator.validate_graph``; unregistered, the Graph workflow's
own ``graph_validator.validate_graph`` runs, as before 0061.
"""
from __future__ import annotations

from flowgate.flow.graph.validation import registration, validator
from flowgate.flow.graph.validation.run_scope import run_scope


def register() -> None:
    registration.register_scope(run_scope)
    registration.register_validator(validator.validate_graph)


def unregister() -> None:
    registration.unregister_validator()
