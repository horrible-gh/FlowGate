"""PostgreSQL checkout validation and the confirmed close of a sqloader database object.

Never replay application statements or transactions.
"""
import logging
import time
from types import MethodType
from flowgate.infra.db.dialect import MYSQL, POSTGRESQL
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

class ConnectionsNotClosed(RuntimeError):
    """The connections of a database object are not known to be closed."""

def close_confirmed(db):
    """Close a sqloader database object; raise unless every connection it held is seen closed.

    psycopg2's ``closeall`` swallows the error of each connection and still marks the pool closed,
    so a close that returned proves nothing.
    """
    try:
        held, pool = _held_connections(db)
    except Exception as exc:
        raise ConnectionsNotClosed(f"held connections could not be read ({type(exc).__name__})") from exc
    problems = []
    try:
        db.close()
    except Exception as exc:
        problems.append(f"close failed ({type(exc).__name__})")
    unconfirmed = sum(not _is_closed(conn) for conn in held)
    if unconfirmed:
        problems.append(f"{unconfirmed} of {len(held)} connection(s) not confirmed closed")
    if pool is not None and not _is_pool_closed(pool):
        problems.append("pool not confirmed closed")
    if problems:
        raise ConnectionsNotClosed("; ".join(problems))

def _held_connections(db):
    """The connections ``db`` keeps between queries, and its pool when it has one."""
    if db.db_type == POSTGRESQL:
        # psycopg2 has no public list of them: idle ones are in _pool, borrowed ones in _used.
        return [*db.pool._pool, *db.pool._used.values()], db.pool
    if db.db_type == MYSQL:
        return [db.conn], None
    return [], None

def _is_closed(conn):
    try:
        if hasattr(conn, "open"):   # pymysql
            return conn.open is False
        return isinstance(conn.closed, int) and conn.closed != 0   # psycopg2: 0 is open
    except Exception:
        return False

def _is_pool_closed(pool):
    try:
        return pool.closed is True
    except Exception:
        return False

def install_checkout_validation(db):
    # This adapter is deliberately scoped to the pinned sqloader PostgreSQL wrapper.
    from sqloader.postgresql import PostgreSQLWrapper
    if not isinstance(db, PostgreSQLWrapper) or getattr(db, "_flowgate_validated", False):
        return
    db._checkout = MethodType(_checkout, db)
    db._flowgate_validated = True

def _checkout(db):
    # A whole idle pool can have died together. Drain all old entries before giving up.
    for attempt in range(db.pool_max + 1):
        conn = db.pool.getconn()
        try:
            if db._is_stale(conn):
                db._discard(conn)
                continue
            conn.autocommit = False
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1")
            conn.rollback()  # No implicit ping transaction may reach the caller.
        except Exception as exc:
            db._discard(conn)
            log.warning("database checkout failed type=%s attempt=%s request_id=%s", type(exc).__name__, attempt + 1, current_request_id() or "-")
            if not unavailable(exc) or attempt == db.pool_max:
                raise
            continue
        with db._meta_lock:
            db._conn_meta.setdefault(id(conn), {"created": time.monotonic()})["returned"] = None
        return conn
    from psycopg2 import OperationalError
    raise OperationalError("No healthy database connection available")
