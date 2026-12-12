"""Work plan deploy port handler: how the WP read and saves reach this package.

``flowgate.flow.workplan.plan.card_starts`` defines the port; the composition root (``startup.py``) calls
:func:`register` once at startup.

    card_starts   which deployed cards of a plan already ran (``service.card_starts``): the WP editor locks their
                  instruction choice and the WP saves refuse to change it, as the deploy does
"""
from __future__ import annotations

from flowgate.flow.workplan.plan import card_starts as port

from flowgate.flow.workplan.deploy import service


def register() -> None:
    port.register(service.card_starts)


def unregister() -> None:
    port.unregister()
