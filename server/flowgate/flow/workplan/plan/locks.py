"""The work plan save lock.

an advisory lock allowing only one save per document at a time. Same mechanism and same reason as
document-number reservation (numbering_service._get_lock): every invariant of the form "two concurrent requests,
only one wins" rests on this in-process lock. The lock is per document, so requests saving different plans never
wait on each other.
"""
from __future__ import annotations

import threading

_save_locks: dict[str, threading.Lock] = {}
_save_locks_meta = threading.Lock()


def plan_save_lock(doc_id: str) -> threading.Lock:
    with _save_locks_meta:
        lock = _save_locks.get(doc_id)
        if lock is None:
            lock = threading.Lock()
            _save_locks[doc_id] = lock
        return lock
