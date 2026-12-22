"""Refuses to run FlowGate with more than one server process. Standard library only.

``stg.py`` checks its setting before uvicorn starts. ``routers/main.py`` calls ``stop_if_worker()`` as its
first statement, because uvicorn's own settings can start several workers as well. uvicorn replaces every
worker that ends, so a refused worker also ends the parent process.
"""
import multiprocessing
import os
import signal
import sys

EXIT_CODE = 78              # EX_CONFIG; deploy/flowgate.service does not restart on it
PARENT_WAIT_SECONDS = 5
REFUSED = "FlowGate does not start with more than one worker"
REPORTING_WORKER = "SpawnProcess-1"


def worker_count(process) -> int:
    """How many workers uvicorn started this process as one of; 1 for every other process."""
    config = (getattr(process, "_kwargs", None) or {}).get("config")
    if type(config).__module__ != "uvicorn.config" or config.should_reload:
        return 1
    return config.workers


def report(count: int, source: str = "workers") -> None:
    """Write the reason to stderr in one piece; a failed write does not stop the refusal."""
    text = (f"{REFUSED}: {source}={count}.\n"
            "Live notifications and work locks exist inside one process only.\n"
            "Set the value in use to 1: FLOWGATE_WORKERS, --workers, WEB_CONCURRENCY, UVICORN_WORKERS.\n")
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except (AttributeError, OSError, ValueError):
        pass


def require_single(count: int, source: str) -> None:
    """End this process when ``source`` asks for more than one worker."""
    if count > 1:
        report(count, source)
        sys.exit(EXIT_CODE)


def _stop_parent(parent) -> None:
    if not parent.is_alive() or parent.pid != os.getppid():
        return
    try:
        # Windows: os.kill ends the process with this exit code.
        os.kill(parent.pid, EXIT_CODE if os.name == "nt" else signal.SIGTERM)
    except OSError:
        pass


def stop_if_worker() -> None:
    """In one of several uvicorn workers: end the whole server. Returns in every other process."""
    process = multiprocessing.current_process()
    count = worker_count(process)
    if count <= 1:
        return
    # uvicorn's handler only sets a flag, which nothing reads while the app is being imported.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    parent = multiprocessing.parent_process()
    if process.name == REPORTING_WORKER:
        report(count)
    else:
        parent.join(PARENT_WAIT_SECONDS)
    _stop_parent(parent)
    parent.join(PARENT_WAIT_SECONDS)
    os._exit(EXIT_CODE)
