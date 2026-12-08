"""Diagnostic trace of one check card target view: where the view spent its budget.

Split out of ``target.py``, which imports ``_traced_read`` from here and re-exports the other names
lazily (module ``__getattr__``), so ``flowgate.delivery.gate.merge.finalize.target`` still exports them.
This module must not import ``target`` (that would add an import cycle).
"""
from __future__ import annotations

import contextvars
import threading
import time
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError


# ── the earlier change the earlier implementation (T-0, NR (c)): one diagnostic line for a lookup that did not list ─────────────────
# Diagnostics only: the trace lives in a context variable of one ``check_target_view`` call, is never part of its
# response or of the cached snapshot, and is written as one WARNING line only when the view ends ``failed`` /
# ``timeout`` (or ``git_unavailable``). It says which shared read, which name and which stage the budget went to, so
# H1 (timeout, H1-b: ``inspect_workspace``), H2 (a shared read failed) and H3 (one name's unclassified error) can be
# told apart from the server log -- including the GitServiceError path of ``_compute_snapshot``, which logs nothing
# else, and the judgement ``_entry_of`` adds for a stored target a cached / joined snapshot did not hold.
CHECK_TRACE_SLOWEST = 5
_check_trace: contextvars.ContextVar[Optional["_CheckTrace"]] = contextvars.ContextVar(
    "flowgate_check_target_trace", default=None)


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


def _error_label(exc: BaseException) -> str:
    if isinstance(exc, GitServiceError):
        details = exc.details if isinstance(exc.details, dict) else {}
        reason = details.get("reason")
        return f"GitServiceError:{exc.code}" + (f"/{reason}" if reason else "")
    return type(exc).__name__


class _CheckTrace:
    """Where one ``check_target_view`` spent its budget (shared reads run in pool threads: guarded by ``lock``)."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.source = "computed"          # computed | cache | joined (another request's computation)
        self.stage = "basis"              # basis | flight_wait | shared_reads | names | extra | entries
        self.basis_ms: Optional[int] = None
        self.shared: dict[str, int] = {}  # shared read -> ms (checkout, refs, slots, floor, containing, dirty)
        self.failed_read: Optional[str] = None
        self.failed_name: Optional[str] = None
        self.error: Optional[str] = None
        self.listed: Optional[int] = None
        self.names: list[tuple[int, str]] = []   # (ms, name) of each listed name judged
        # (ms, name) of each name ``_entry_of`` judged on its own (a stored target / work base the snapshot -- often
        # a cached or joined one -- did not hold): the stage ``entries`` time, which ``names`` / ``extra`` never see
        self.entries: list[tuple[int, str]] = []
        self.inspect_calls = 0
        self.inspect_ms = 0.0
        self.extra_ms = 0.0


def _trace_stage(trace: Optional[_CheckTrace], stage: str) -> None:
    if trace is not None:
        trace.stage = stage


def _trace_error(trace: Optional[_CheckTrace], exc: BaseException) -> None:
    if trace is not None and trace.error is None:
        trace.error = _error_label(exc)


def _traced_read(label: str, fn, *args):
    """A shared read of the snapshot, timed into the view's trace (none: called as is)."""
    trace = _check_trace.get()
    if trace is None:
        return fn(*args)
    started = time.monotonic()
    try:
        return fn(*args)
    except BaseException as exc:
        with trace.lock:
            if trace.failed_read is None:
                trace.failed_read = f"{label}:{_error_label(exc)}"
        raise
    finally:
        with trace.lock:
            trace.shared[label] = _ms(time.monotonic() - started)


def _traced_name(trace: Optional[_CheckTrace], name: str, judge, *, kind: str):
    """One name's judgement, timed into the view's trace; the name that raised is kept (H3: an unclassified error of
    one name). ``kind``: ``listed`` (a listed local branch of the snapshot), ``extra`` (the snapshot's work base /
    stored target outside the list) or ``entry`` (``_entry_of``'s own judgement of a name the snapshot lacked)."""
    if trace is None:
        return judge()
    started = time.monotonic()
    try:
        return judge()
    except BaseException:
        if trace.failed_name is None:
            trace.failed_name = name
        raise
    finally:
        elapsed = time.monotonic() - started
        if kind == "listed":
            trace.names.append((_ms(elapsed), name))
        elif kind == "entry":
            trace.entries.append((_ms(elapsed), name))
        else:
            trace.extra_ms += elapsed
