"""Which errors mean that the database is unavailable, and the 503 that answers them.

Never replay application statements or transactions.
"""
import logging
from flowgate.infra.observability import current_request_id

log = logging.getLogger(__name__)

def unavailable(exc):
    """Driver availability errors only; invalid credentials remain auth failures."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if type(exc).__name__ in {"OperationalError", "InterfaceError", "PoolTimeoutError", "PoolError"}:
            return True
        exc = exc.__cause__ or exc.__context__
    return False

def auth_unavailable(exc):
    from fastapi import HTTPException
    log.warning("database unavailable during authentication type=%s request_id=%s", type(exc).__name__, current_request_id() or "-")
    return HTTPException(503, "Authentication service temporarily unavailable", headers={"Retry-After": "1"})
