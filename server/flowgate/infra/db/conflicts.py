"""What MySQL/MariaDB asks of a caller when another connection changed the same rows meanwhile.

The other databases keep their behaviour: there every helper of this module runs the operation once, as it is.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Callable, Iterator, TypeVar

from flowgate.infra.db import dialect
from flowgate.infra.db.connection import FlowGateStore, get_store, in_transaction, is_transient_failure

_log = logging.getLogger(__name__)
_T = TypeVar("_T")

# How often an operation may run when its transaction is given up, the first time included.
TRANSACTION_ATTEMPTS = 5
_SNAPSHOT_ISOLATION = "innodb_snapshot_isolation"


def run_again_when_lost(operation: Callable[[], _T], *, store: FlowGateStore | None = None,
                        answers: tuple[type[Exception], ...] = ()) -> _T:
    """``operation()``, again from its start when MySQL/MariaDB gave its transaction up.

    The server may end one of two transactions that change the same rows (deadlock, lock wait, "Record has changed
    since last read"). The whole operation runs again, because its decisions rest on rows read before, so it may do
    nothing outside its own transactions that must not happen twice. Inside a caller's transaction there is one
    attempt: that transaction is lost as a whole, so only its owner can run it again. ``answers`` are the exceptions
    that are the operation's answer and never a reason to start over.
    """
    starts_over = (store or get_store()).dialect == dialect.MYSQL and not in_transaction()
    attempts = TRANSACTION_ATTEMPTS if starts_over else 1
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except answers:
            raise
        except Exception as exc:
            if attempt == attempts or not is_transient_failure(exc):
                raise
            _log.info("an operation runs again after a lost transaction (%d of %d)", attempt, attempts)
    raise AssertionError("unreachable")


@contextmanager
def locking_reads_see_latest() -> Iterator[None]:
    """Inside a caller's MariaDB transaction, statements that lock a row work on its latest committed value.

    With ``innodb_snapshot_isolation`` on (the default of newer MariaDB) locking a row that changed after the
    transaction's first read gives the whole transaction up. With it off such a statement reads the latest value, as
    MySQL and older MariaDB do. The setting is this connection's own; it is put back when the block ends, so the rest
    of the caller's transaction keeps its rules. A server without the setting, another database and a call outside a
    transaction are left alone.
    """
    store = get_store()
    if store.dialect != dialect.MYSQL or not in_transaction():
        yield
        return
    setting = store._fetch_one(f"SHOW VARIABLES LIKE '{_SNAPSHOT_ISOLATION}'")
    if setting is None or str(setting["Value"]).upper() not in ("ON", "1"):
        yield
        return
    store._execute(f"SET SESSION {_SNAPSHOT_ISOLATION} = OFF")
    try:
        yield
    finally:
        store._execute(f"SET SESSION {_SNAPSHOT_ISOLATION} = ON")
