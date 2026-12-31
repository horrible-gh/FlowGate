"""Flow-level serialization: in-process Flow lock + durable guard row.

Everything written inside ``with_flow_guard`` is one transaction; the guard bump is its first
SQL statement (GUARD_FIRST_STATEMENT). SSE publication is queued with ``after_commit`` by the
body, so it runs after the commit and before the in-process lock is released.

2.6 / 2.7.1: ``run_in_document_guard`` is the one boundary an R↔B conversion and the
attachment writes (upload registration, delete, legacy registration) share. A document in a Flow is
serialized by that Flow's guard; a document without one by its own row lock
(``with_document_lock``). A caller already inside a transaction joins only when that transaction is
the very guard the document needs; any other open transaction is refused before ``body`` runs.

the in-process lock outlives the transaction, the durable lock does not — it ends with the commit or
the rollback, before the queued callbacks run. A file cleanup a guarded write queues therefore runs through
``run_cleanup``: a fresh short transaction whose first statement takes the durable lock again (no guard bump),
so a writer of another process staging files at the same paths is never interleaved with it.

A step that must take a Flow guard itself after a guarded write (a card's question answered under the document's
guard goes on under its Flow's guard) can run neither inside the guard (``with_flow_guard`` refuses an open
transaction) nor in an ``after_commit`` callback (that still runs under the in-process lock, so the same Flow's guard
would wait for itself). ``after_release`` queues it until the guard has committed and released its in-process lock.

T-B4b: ``with_read_snapshot`` is the read unit of a Canvas / Graph / revision response — the
definition and the card title states it carries are read in one transaction that is one snapshot of the database.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Optional, TypeVar

from flowgate.infra.db import dialect as db_dialect
from flowgate.infra.db import request_cache
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db.connection import after_commit, get_store, in_transaction, is_transient_failure
from flowgate.flow.graph.store import definition_store, layout_store

from flowgate.flow.graph.engine.errors import FlowLockTimeout, FlowNotFound

FLOW_LOCK_WAIT_SEC = 30
GUARD_RETRY_SEC = 0.2                           # ``in_guard_order``: between two tries for the durable lock

T = TypeVar("T")
GuardKey = tuple[str, str]                      # ("flow", flow_id) | ("document", doc_id)

_locks: dict[str, threading.Lock] = {}
_doc_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_held = threading.local()                       # the guard this thread's open transaction is
_released = threading.local()                   # ``after_release`` callbacks of this thread's committed guard
_timeout_log: Optional[logging.Logger] = None


def _timeout_logger() -> logging.Logger:
    """This module's logger, its WARNING lines handed to ``logs/default.log``.

    A plain ``getLogger(__name__)`` propagates to a handler-less root (route_logging.get_logger), so the
    FlowLockTimeout of 11/17 15:15 left no line in default.log. Looked up lazily: route_logging lives in the
    services package, imported only when a timeout is actually written.
    """
    global _timeout_log
    if _timeout_log is None:
        logger = logging.getLogger(__name__)
        try:
            from flowgate.infra.process.route_logging import forward_to_file_log
            forward_to_file_log(logger, logging.WARNING)
        except Exception:  # noqa: BLE001 -- the log line must never replace the timeout itself
            pass
        _timeout_log = logger
    return _timeout_log


def lock_timeout(key: str, wait_sec: float, kind: str = "flow", operation: str = "") -> FlowLockTimeout:
    """Write which lock was not acquired, and after how long, then return the ``FlowLockTimeout`` to raise.

    ``kind`` is "flow" (``key`` a Flow id) or "document" (``key`` a doc id without a Flow); ``operation`` names
    the waiter (``with_flow_guard``, ``with_document_lock``, ``module_rename``).
    """
    try:
        _timeout_logger().warning(
            "flow lock timeout: %s lock %s not acquired in %ss (%s, thread %s)",
            kind, key, wait_sec, operation or "-", threading.current_thread().name)
    except Exception:  # noqa: BLE001 -- logging must never break the caller
        pass
    return FlowLockTimeout(key, kind=kind, wait_sec=wait_sec)


class GuardNotHeld(RuntimeError):
    """A guarded write was called inside a transaction that is not the guard its document needs."""

    def __init__(self, wanted: GuardKey, held: Optional[GuardKey]) -> None:
        super().__init__(f"guard {wanted} required, the open transaction holds {held}")
        self.wanted, self.held = wanted, held


def _named_lock(table: dict[str, threading.Lock], key: str) -> threading.Lock:
    with _locks_guard:
        lock = table.get(key)
        if lock is None:
            lock = table[key] = threading.Lock()
        return lock


def _flow_lock(flow_id: str) -> threading.Lock:
    return _named_lock(_locks, flow_id)


def held_guard() -> Optional[GuardKey]:
    """The guard whose transaction this thread is inside, or None (none, or a plain transaction)."""
    return getattr(_held, "key", None)


@contextmanager
def _holding(key: GuardKey) -> Iterator[None]:
    previous = held_guard()
    _held.key = key
    try:
        yield
    finally:
        _held.key = previous


def after_release(callback: Callable[[], object]) -> bool:
    """Queue ``callback`` to run once the guard this thread is inside has committed and released its in-process lock.

    Returns False outside a guard (no guard to wait for): the caller runs it inline. A rollback drops it, and a callback
    that raises is logged and skipped -- the guarded write it follows is committed already (best effort, as
    ``after_commit``). Callbacks run in the order queued, on this thread, outside any transaction, so one may take a
    Flow guard (the same Flow's included) or queue another."""
    if held_guard() is None or not in_transaction():
        return False
    return after_commit(lambda: _released_queue().append(callback))


def _released_queue() -> list:
    queue = getattr(_released, "queue", None)
    if queue is None:
        queue = _released.queue = []
    return queue


def _run_released() -> None:
    """The ``after_release`` callbacks of the guard this thread just left (its lock released, no transaction open)."""
    if in_transaction():
        return
    while True:
        queue = getattr(_released, "queue", None)
        if not queue:
            return
        _released.queue = []
        for callback in queue:
            try:
                callback()
            except Exception:  # noqa: BLE001 -- the guarded write is committed; its follow-up never fails it
                logging.getLogger(__name__).warning("after-release callback failed", exc_info=True)


def with_flow_guard(flow_id: str, body: Callable[[], T]) -> T:
    # E-01: entering from inside another transaction would make the bump not the
    # first statement and could nest two Flow guards.
    assert not in_transaction(), "with_flow_guard must not run inside an open transaction"
    lock = _flow_lock(flow_id)
    if not lock.acquire(timeout=FLOW_LOCK_WAIT_SEC):
        raise lock_timeout(flow_id, FLOW_LOCK_WAIT_SEC, "flow", "with_flow_guard")
    try:
        try:
            layout_store.ensure_guard_row(flow_id)
        except Exception:
            if db_groups.get_by_id(flow_id) is None:
                raise FlowNotFound(flow_id)
            raise
        with get_store().transaction():
            if layout_store.bump_guard(flow_id) == 0:
                raise FlowNotFound(flow_id)
            with _holding(("flow", flow_id)):
                return body()
    finally:
        lock.release()
        try:
            from flowgate.flow.graph.ports.card_document_ports import document_write_released
            document_write_released()
        finally:
            _run_released()


def with_flow_write(flow_id: str, body: Callable[[], T],
                    before: Optional[Callable[[], Callable[[], object]]] = None) -> T:
    """One transaction under the Flow guard for rows and files that are no Flow state (message media).

    Unlike ``with_flow_guard`` the guard row is looked up and made inside the transaction: a Flow renamed meanwhile
    never gets a row again under its old id (SQLite applies the foreign key on that connection only).

    ``before`` does the file work under the Flow lock ahead of the transaction, so that work holds no database write
    lock (SQLite has one for the whole database, and an identifier change request writes before it asks for the Flow
    lock). It answers how to take the work back, which is called under the lock when anything after it fails."""
    assert not in_transaction(), "with_flow_write must not run inside an open transaction"
    lock = _flow_lock(flow_id)
    if not lock.acquire(timeout=FLOW_LOCK_WAIT_SEC):
        raise lock_timeout(flow_id, FLOW_LOCK_WAIT_SEC, "flow", "with_flow_write")
    ensuring = False
    undo = None
    try:
        if before is not None:
            request_cache.invalidate()                      # the Flow may have been renamed since it was read
            if db_groups.get_by_id(flow_id) is None:
                raise FlowNotFound(flow_id)
            undo = before()
        with get_store().transaction():
            if layout_store.bump_guard(flow_id) == 0:       # the first statement
                if db_groups.get_by_id(flow_id) is None:
                    raise FlowNotFound(flow_id)
                ensuring = True
                layout_store.ensure_guard_row(flow_id)
                ensuring = False
                layout_store.bump_guard(flow_id)
            return body()
    except BaseException as exc:
        if undo is not None:
            undo()
        if isinstance(exc, Exception) and ensuring and db_groups.get_by_id(flow_id) is None:
            raise FlowNotFound(flow_id) from None
        raise
    finally:
        lock.release()


# The first statement of a read unit, by dialect: it makes the unit's reads one snapshot. SQLite: the driver opens no
# transaction for a SELECT, so a deferred BEGIN (the snapshot starts at the first read and lasts to the commit). PostgreSQL:
# READ COMMITTED takes a snapshot per statement, so the unit asks REPEATABLE READ. MySQL / MariaDB: InnoDB's snapshot now.
READ_SNAPSHOT_STATEMENTS = {
    db_dialect.SQLITE: "BEGIN",
    db_dialect.POSTGRESQL: "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
    db_dialect.MYSQL: "START TRANSACTION WITH CONSISTENT SNAPSHOT",
}


def with_read_snapshot(body: Callable[[], T]) -> T:
    """One transaction, one snapshot, for the reads of a response.

    The Graph definition (draft, revisions, ownership) and the card title states ``body`` reads come from one moment:
    a write committed meanwhile is either wholly seen or not at all. Inside an open transaction (a Flow guard) ``body``
    joins it, the guard's reads being one unit already. Nothing here takes the Flow guard, so a step that may write
    under it (``ensure_identity``, a run reconcile) runs before this unit, never inside it.
    """
    if in_transaction():
        return body()
    store = get_store()
    with store.transaction():
        store._execute(READ_SNAPSHOT_STATEMENTS.get(getattr(store, "dialect", db_dialect.SQLITE), "BEGIN"))
        return body()


def lock_document_row(doc_id: str) -> None:
    """The durable half of ``with_document_lock``; the first statement of its transaction.

    PostgreSQL / MySQL: ``SELECT … FOR UPDATE`` takes the row lock and, being a locking read, waits
    for a writer holding it and then reads the committed row (a row deleted meanwhile locks nothing
    and the body's own re-read refuses). SQLite has no row lock and no ``FOR UPDATE``: a no-op UPDATE
    takes the database write lock instead, which serializes every writer of every document.
    """
    store = get_store()
    if getattr(store, "dialect", db_dialect.SQLITE) == db_dialect.SQLITE:
        store._execute_affected("UPDATE documents SET updated_at = updated_at WHERE doc_id = ?", [doc_id])
    else:
        store._fetch_one("SELECT doc_id FROM documents WHERE doc_id = ? FOR UPDATE", [doc_id])


def with_document_lock(doc_id: str, body: Callable[[], T]) -> T:
    """The guard of a document without a Flow: in-process lock + the document row lock."""
    assert not in_transaction(), "with_document_lock must not run inside an open transaction"
    lock = _named_lock(_doc_locks, doc_id)
    if not lock.acquire(timeout=FLOW_LOCK_WAIT_SEC):
        raise lock_timeout(doc_id, FLOW_LOCK_WAIT_SEC, "document", "with_document_lock")
    try:
        with get_store().transaction():
            lock_document_row(doc_id)
            with _holding(("document", doc_id)):
                return body()
    finally:
        lock.release()
        try:
            from flowgate.flow.graph.ports.card_document_ports import document_write_released
            document_write_released()
        finally:
            _run_released()


def lock_flow_guard_row(flow_id: str) -> None:
    """The durable half of the Flow guard without a bump (a cleanup changes no Flow state).

    PostgreSQL / MySQL lock the guard row (``FOR UPDATE``); SQLite takes its write lock with a no-op UPDATE.
    """
    store = get_store()
    if getattr(store, "dialect", db_dialect.SQLITE) == db_dialect.SQLITE:
        store._execute_affected("UPDATE graph_flow_guards SET guard_seq = guard_seq WHERE group_id = ?", [flow_id])
    else:
        store._fetch_one("SELECT group_id FROM graph_flow_guards WHERE group_id = ? FOR UPDATE", [flow_id])


def in_guard_order(flow_id: str, body: Callable[[], T]) -> T:
    """Run ``body`` in one transaction that is wholly before or wholly after every ``with_flow_guard`` one of the Flow.

    Its first statement takes the guard's durable lock, the one a guard's own transaction starts with; no in-process
    lock is taken and the guard is not bumped. For a write that must keep that order and must happen (the end of a
    command run beside its Stop): a lock not given in time is asked for again, and ``body`` never runs without it.
    ``body`` may run again after a rollback, so it only reads and writes the database.
    """
    assert not in_transaction(), "in_guard_order must not run inside an open transaction"
    while True:
        try:
            with get_store().transaction():
                lock_flow_guard_row(flow_id)
                return body()
        except Exception as exc:
            if not is_transient_failure(exc):
                raise
            _timeout_logger().warning("flow guard row %s not locked, asked for again: %s", flow_id, exc)
        time.sleep(GUARD_RETRY_SEC)


def lock_durably(key: GuardKey) -> None:
    """The durable half of the guard ``key``: the Flow guard row, or the document row."""
    if key[0] == "flow":
        lock_flow_guard_row(key[1])
    else:
        lock_document_row(key[1])


def run_cleanup(key: GuardKey, body: Callable[[], T], what: str = "cleanup") -> T:
    """Run a file cleanup queued by a guarded write, after that write's commit / rollback.

    The cleanup's own transaction takes the durable lock of ``key`` as its first statement and holds it while
    ``body`` checks and removes, so it waits for a writer of another process that is staging under that guard
    (and then sees its committed rows), and that writer waits for it. ``key`` is the guard the *next* writer of
    the paths takes: after a commit the guard of the document as committed, after a rollback the one held.
    The in-process lock of this process, if any, stays with the caller; nothing here takes it.
    """
    assert not in_transaction(), f"run_cleanup must not run inside an open transaction ({what})"
    with get_store().transaction():
        lock_durably(key)
        return body()


def document_guard_key(doc: Optional[dict], doc_id: str) -> GuardKey:
    """Which guard serializes writes to ``doc``: its Flow's when the Flow exists, else its own row."""
    flow_id = (doc or {}).get("group_id")
    if flow_id and definition_store.available() and db_groups.get_by_id(flow_id) is not None:
        return ("flow", flow_id)
    return ("document", doc_id)


def run_in_document_guard(doc_id: str, body: Callable[[], T]) -> T:
    """One guarded transaction for a write to ``doc_id``.

    Inside an open transaction ``body`` joins only when that transaction is the guard this document
    needs (re-entry runs the guard once; the commit / rollback callbacks stay with the outermost frame).
    A plain transaction or another Flow's guard raises ``GuardNotHeld`` before ``body`` runs, so nothing
    is staged without the lock. Otherwise the guard is taken here and the document's guard is checked
    again under it: a document that is gone meanwhile is left to ``body`` to refuse.
    """
    key = document_guard_key(db_docs.get_by_id(doc_id), doc_id)
    if in_transaction():
        if held_guard() != key:
            raise GuardNotHeld(key, held_guard())
        return body()

    def checked() -> T:
        now = db_docs.get_by_id(doc_id)
        if now is not None and document_guard_key(now, doc_id) != key:
            raise GuardNotHeld(document_guard_key(now, doc_id), key)
        return body()

    if key[0] == "flow":
        return with_flow_guard(key[1], checked)
    return with_document_lock(doc_id, checked)
