"""The AI invoke engine's log channel and its ``ai_invoke_service`` compatibility seam.

Kept apart from ``runtime`` so that the modules ``runtime`` re-exports (``runtime_params``,
``run_scratch``) can use both without importing ``runtime``. ``runtime`` re-exports
``logger`` and ``_svc``, so ``from flowgate.ai.invoke.engine.runtime import logger, _svc``
keeps working.
"""

from __future__ import annotations

import logging

# The engine's log channel keeps its historical name: `caplog`/handler
# configuration and every existing log line in this subsystem were written
# against `flowgate.ai.invoke.service`, and a package move
# is not a reason to renumber them. Every module in the package imports this
# one logger rather than making its own.
logger = logging.getLogger("flowgate.ai.invoke.service")


def _svc():
    """The `ai_invoke_service` compatibility shim, resolved at CALL time.

    The package's one compatibility seam, defined here and imported by every module
    that needs it, so there is a single place that explains it.

    WHY a lookup and not an import: every `monkeypatch.setattr(<any alias of
    ai_invoke_service>, "<name>", fake)` in the existing suite replaces the attribute on
    THAT module object, so a seam has to be read from it at the moment of use, not bound
    once at import time. Roughly thirty tests reset the run registry the same way, with
    a whole-object `svc._runs = {...}` reassignment a bound name would never see.

    WHY at call time and not a module-level `import ai_invoke_service as svc`: that
    import would put the shim back into this package's own graph and make the direction
    cyclic -- `ai_invoke_service` -> `facade` -> every module here -> `ai_invoke_service`
    -- which breaks the moment a fresh interpreter enters at `facade`. Deferring it keeps
    the package's imports strictly one-way while leaving the seam
    working byte for byte. It is the pattern the pre-package `ai_invoke_runtime.py`
    already used for exactly this reason.
    """
    from flowgate.ai.invoke import service as ai_invoke_service
    return ai_invoke_service
