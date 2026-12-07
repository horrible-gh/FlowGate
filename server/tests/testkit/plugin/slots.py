"""Self-check worker slots and safe parallel distribution.

Self-check reserves R processors per run and binds the whole process tree to them. This
cooperative guard keeps pytest from creating more than R xdist workers and wasting time sharing
those processors. The behaviour mirrors the product's slot rule and must not change here.

When Self-check supplies ``slot-0`` .. ``slot-<R-1>`` in the run's temporary directory:

- Each pytest process that runs tests (serial session or xdist worker) holds an OS file lock on
  one free slot until it exits; the OS releases it after a crash.
- Applied workers = min(requested count, free slots). The controller runs no tests; it hands
  its reserved slots to the workers as they start.
- With no free slot (nested pytest) the run goes serially without a slot or xdist worker; it
  neither waits nor fails. A worker that loses its slot handoff race fails without running tests.

With no pool information (a run outside Self-check) nothing happens.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

SLOT_DIR_ENV = "FLOWGATE_SELFCHECK_SLOT_DIR"
SLOTS_ENV = "FLOWGATE_SELFCHECK_SLOTS"

# A file must stay on one worker: module fixtures and import-time state are shared per file.
SAFE_DIST_MODES = ("no", "loadfile", "loadscope")

_slot_handles: list = []   # slot files whose lock this process holds for its whole life
_slot_handoff: list = []   # controller: (index, handle) counted for workers not started yet
_slot_state: dict = {}     # what the result block reports (requested / applied / source)


def state() -> "dict | None":
    """The slot pool account of this run, or None outside a pool."""
    return dict(_slot_state) or None


def dist_mode_problem(numprocesses, dist) -> "str | None":
    """None for a safe parallel configuration, otherwise the rejection reason."""
    if not numprocesses:
        return None
    if dist in SAFE_DIST_MODES:
        return None
    return (
        f"--dist {dist} cannot be used for parallel runs: a test file must stay on one worker. "
        "Run with `-n <workers> --dist loadfile`."
    )


def slot_pool() -> "tuple[Path, int] | None":
    raw_dir, raw_size = os.environ.get(SLOT_DIR_ENV), os.environ.get(SLOTS_ENV)
    if not raw_dir or not raw_size:
        return None
    try:
        size = int(raw_size)
    except ValueError:
        return None
    pool = Path(raw_dir)
    if size < 1 or not pool.is_dir():
        return None
    return pool, size


def lock_slot(path: Path):
    """An open handle holding ``path``'s exclusive lock, or None when another process holds it."""
    try:
        handle = open(path, "a+b")
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def take_slots(pool: Path, size: int, wanted: int, first=None) -> list:
    order = list(range(size))
    if isinstance(first, int) and 0 <= first < size:
        order.remove(first)
        order.insert(0, first)
    taken = []
    for index in order:
        if len(taken) >= wanted:
            break
        handle = lock_slot(pool / f"slot-{index}")
        if handle is not None:
            taken.append((index, handle))
    return taken


def processor_count() -> "int | None":
    """How many processors this process may run on: the run tree's limit inside Self-check."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t),
                                                        ctypes.POINTER(ctypes.c_size_t)]
            mine, system = ctypes.c_size_t(), ctypes.c_size_t()
            if not kernel32.GetProcessAffinityMask(kernel32.GetCurrentProcess(), ctypes.byref(mine),
                                                   ctypes.byref(system)):
                return None
            return bin(mine.value).count("1") or None
        return len(os.sched_getaffinity(0)) or None
    except Exception:
        return None


def apply_slot_pool(config) -> None:
    pool = slot_pool()
    if pool is None:
        return
    directory, size = pool
    workerinput = getattr(config, "workerinput", None)
    if workerinput is not None:
        taken = take_slots(directory, size, 1, workerinput.get("flowgate_slot"))
        if not taken:
            raise pytest.UsageError(
                "Self-check worker slot pool: no free slot for this xdist worker (lost a race); "
                "it runs no test and the run fails rather than exceed the reservation.")
        _slot_handles.append(taken[0][1])
        return
    option = config.option
    distributed = (getattr(option, "dist", "no") or "no") != "no"
    requested = len(getattr(option, "tx", None) or []) if distributed else 0
    if requested:
        taken = take_slots(directory, size, requested)
        if taken:
            option.numprocesses = len(taken)
            option.tx = ["popen"] * len(taken)
            _slot_handoff.extend(taken)
        else:
            option.numprocesses = 0
            option.tx = []
            option.dist = "no"
        applied, source = len(taken), ("pool" if taken else "none")
    else:
        taken = take_slots(directory, size, 1)
        _slot_handles.extend(handle for _index, handle in taken)
        applied, source = 0, ("pool" if taken else "none")
    _slot_state.update(requested=requested, applied=applied, slot_source=source, pool_size=size,
                       cpu_limit=processor_count())


def pytest_configure(config):
    # Check only the controller; workers run their allocation serially and have no dist setting.
    if getattr(config, "workerinput", None) is None:
        problem = dist_mode_problem(
            getattr(config.option, "numprocesses", None),
            getattr(config.option, "dist", "no"),
        )
        if problem:
            raise pytest.UsageError(problem)
    # Runs before xdist's own (trylast) configure, so a lowered worker count is what xdist starts.
    apply_slot_pool(config)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """Controller, right before an xdist worker starts: hand it one of the counted slots."""
    if _slot_handoff:
        index, handle = _slot_handoff.pop(0)
        node.workerinput["flowgate_slot"] = index
        handle.close()


def pytest_unconfigure(config):
    while _slot_handoff:
        _slot_handoff.pop()[1].close()
    while _slot_handles:
        _slot_handles.pop().close()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    workers = getattr(config.option, "numprocesses", None)
    if workers:
        terminalreporter.write_sep("=", "parallel run")
        terminalreporter.write_line(
            f"  {workers} workers / --dist {getattr(config.option, 'dist', 'no')}: split by file only. "
            "The verdict must match a serial run."
        )
