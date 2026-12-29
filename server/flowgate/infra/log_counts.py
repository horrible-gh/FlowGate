"""One log line per reason for a sweep, in place of one line per item.

A check that many callers share logs why it refused an item. A sweep over every Flow or workspace opens ``counting``
around its loop: until the loop ends the check hands its routine results to ``counted``, and the sweep logs the totals.
Everywhere else (other threads included) ``counted`` answers False and the check logs its own line as before.

A state that is looked at again and again logs only when it changes: ``changed`` remembers the last value per key.
"""
from __future__ import annotations

import threading
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Hashable, Iterator, Mapping

_open: ContextVar[Mapping[str, Counter]] = ContextVar("flowgate_log_counts", default={})


@contextmanager
def counting(topic: str, log_total: Callable[[Hashable, int], None]) -> Iterator[None]:
    """Count the ``topic`` results of this context; ``log_total(key, count)`` runs once per key, also after an error."""
    counts: Counter = Counter()
    token = _open.set({**_open.get(), topic: counts})
    try:
        yield
    finally:
        _open.reset(token)
        for key, count in counts.items():
            log_total(key, count)


def counted(topic: str, key: Hashable) -> bool:
    """True when a sweep of this context counts ``topic``: the caller does not log the item itself."""
    counts = _open.get().get(topic)
    if counts is None:
        return False
    counts[key] += 1
    return True


_UNSEEN = object()
_last: dict[tuple[str, Hashable], Hashable] = {}
_last_lock = threading.Lock()


def changed(topic: str, key: Hashable, value: Hashable) -> bool:
    """True when ``value`` differs from the last one this process saw for ``key`` of ``topic``; a first value counts."""
    with _last_lock:
        if _last.get((topic, key), _UNSEEN) == value:
            return False
        _last[topic, key] = value
        return True
