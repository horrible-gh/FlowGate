"""Per-file time limit and per-test hang watch.

One limit: a test file gets 120 seconds (``--fg-file-limit``). The time of a file is the setup,
call and teardown time of its tests; work wrapped in :func:`session_prep` (the once-per-session
database and git originals) is not counted. When a file reaches its limit the watch prints the
running test and every thread's stack to stderr and ends the pytest process with exit status 70:
a thread-based stop works the same on Windows and POSIX and also breaks a call blocked in C.
``tools/test_run.py`` reads the progress file (``--fg-file-times-out``), reports that file as over
the limit and goes on with the files that have not run yet. Under pytest-xdist the worker crash is
reported as a failed test and the other workers go on.

The hang watch is a second, independent timer: every test also has its own limit,
``FLOWGATE_TEST_TIMEOUT`` seconds (default 900, ``0`` turns it off) or
``@pytest.mark.timeout(seconds)``. It keeps running during :func:`session_prep`, so a database
migration or git preparation that hangs is still stopped. Whichever limit is reached first stops
the run, and the record of the stop carries the file time used so far. A limit is never raised to
hide a slow file: split the file instead.
"""
from __future__ import annotations

import faulthandler
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

FILE_LIMIT_SECONDS = 120.0
TEST_TIMEOUT_ENV = "FLOWGATE_TEST_TIMEOUT"
DEFAULT_TEST_SECONDS = 900.0
EXIT_STATUS = 70
_PLUGIN_NAME = "flowgate-file-limits"
_SUMMARY_ROWS = 30

_active: "FileWatch | None" = None


def pytest_addoption(parser):
    group = parser.getgroup("flowgate")
    group.addoption(
        "--fg-file-limit", action="store", type=float, default=FILE_LIMIT_SECONDS, dest="fg_file_limit",
        help=f"Seconds one test file may take (default {FILE_LIMIT_SECONDS:g}; 0 turns the limit off).",
    )
    group.addoption(
        "--fg-file-times-out", action="store", default=None, dest="fg_file_times_out",
        help="Append per-file progress records (JSON lines: start / end / killed) to this file.",
    )


def hang_limit_for(item) -> float:
    """Seconds this test may run; 0 means unlimited. The marker beats the environment."""
    marker = item.get_closest_marker("timeout")
    if marker is not None:
        raw = marker.args[0] if marker.args else marker.kwargs.get("timeout", marker.kwargs.get("seconds"))
    else:
        raw = os.environ.get(TEST_TIMEOUT_ENV)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TEST_SECONDS
    return value if value > 0 else 0.0


@contextmanager
def session_prep():
    """Exclude once-per-session preparation (database / git originals) from the file time.

    Only the file limit is paused; the hang watch of the running test stays armed.
    """
    watch = _active
    started = time.monotonic()
    if watch is not None:
        watch.pause()
    try:
        yield
    finally:
        if watch is not None:
            watch.resume(time.monotonic() - started)


class FileWatch:
    def __init__(self, config):
        self.config = config
        self.limit = max(0.0, float(config.getoption("fg_file_limit") or 0.0))
        self.out = config.getoption("fg_file_times_out")
        self.seconds: dict[str, float] = {}
        self._keys: dict[str, str] = {}
        self._file = None
        self._started = None          # monotonic start of the running test
        self._excluded = 0.0          # session preparation inside the running test
        self._paused_at = None        # start of the session preparation in progress
        self._hang_timer = None       # per-test hang watch; never paused
        self._hang_expiry = None
        self._file_timer = None       # file limit; paused during session preparation
        self._file_expiry = None
        self._file_deadline = None
        self._file_remaining = None

    def _key(self, item) -> str:
        raw = str(item.path)
        key = self._keys.get(raw)
        if key is None:
            path = Path(raw).resolve()
            try:
                key = path.relative_to(Path(str(self.config.rootpath)).resolve()).as_posix()
            except ValueError:
                key = path.as_posix()
            self._keys[raw] = key
        return key

    def over_limit(self) -> list[str]:
        if not self.limit:
            return []
        return sorted(key for key, seconds in self.seconds.items() if seconds > self.limit)

    def _emit(self, record: dict) -> None:
        if not self.out:
            return
        try:
            with open(self.out, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=True) + "\n")
        except OSError:
            pass

    # timers ------------------------------------------------------------------
    def _timer(self, seconds: float, expiry) -> threading.Timer:
        timer = threading.Timer(seconds, self._expired, args=(expiry,))
        timer.daemon = True
        timer.start()
        return timer

    def _arm(self, item, key: str) -> None:
        test_seconds = hang_limit_for(item)
        if test_seconds:
            reason = f"its {test_seconds:g}s test limit ({TEST_TIMEOUT_ENV} / @pytest.mark.timeout)"
            self._hang_expiry = (item.nodeid, key, reason, "test")
            self._hang_timer = self._timer(test_seconds, self._hang_expiry)
        if self.limit:
            remaining = max(self.limit - self.seconds.get(key, 0.0), 0.05)
            self._file_expiry = (item.nodeid, key, f"the {self.limit:g}s limit of its file", "file")
            self._file_deadline = time.monotonic() + remaining
            self._file_timer = self._timer(remaining, self._file_expiry)

    def _disarm(self) -> None:
        timers = (self._hang_timer, self._file_timer)
        self._hang_timer = self._file_timer = None
        self._hang_expiry = self._file_expiry = None
        self._file_deadline = self._file_remaining = None
        for timer in timers:
            if timer is not None:
                timer.cancel()

    def pause(self) -> None:
        """Stop counting file time. The hang watch is left running on purpose."""
        self._paused_at = time.monotonic()
        if self._file_timer is None or self._file_deadline is None:
            return
        self._file_remaining = max(self._file_deadline - time.monotonic(), 0.05)
        timer, self._file_timer = self._file_timer, None
        timer.cancel()

    def resume(self, elapsed: float) -> None:
        self._paused_at = None
        self._excluded += max(0.0, elapsed)
        if self._file_expiry is not None and self._file_remaining is not None:
            remaining, self._file_remaining = self._file_remaining, None
            self._file_deadline = time.monotonic() + remaining
            self._file_timer = self._timer(remaining, self._file_expiry)

    def used(self, key: str) -> float:
        """File time of ``key`` so far, the running test included, session preparation excluded."""
        total = self.seconds.get(key, 0.0)
        if self._started is not None and key == self._file:
            now = time.monotonic()
            in_prep = (now - self._paused_at) if self._paused_at is not None else 0.0
            total += max(0.0, now - self._started - self._excluded - in_prep)
        return total

    def _expired(self, expiry) -> None:
        if expiry is None or (expiry is not self._hang_expiry and expiry is not self._file_expiry):
            return   # the test finished while the timer was firing
        nodeid, key, reason, kind = expiry
        stream = sys.__stderr__ or sys.stderr
        try:
            capture = self.config.pluginmanager.getplugin("capturemanager")
            if capture is not None:
                try:
                    capture.suspend_global_capture(in_=True)   # fd-level capture would swallow the message
                except Exception:
                    pass
            self._emit({"event": "killed", "file": key, "nodeid": nodeid, "reason": reason, "limit": kind,
                        "seconds": round(self.used(key), 3)})
            stream.write(f"\n+++ FLOWGATE TIME LIMIT: {nodeid} exceeded {reason} ({key}); "
                         "stacks of all threads follow +++\n")
            stream.flush()
            faulthandler.dump_traceback(file=stream, all_threads=True)
            stream.flush()
        finally:
            os._exit(EXIT_STATUS)

    # hooks -------------------------------------------------------------------
    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item):
        key = self._key(item)
        if self.limit and self.seconds.get(key, 0.0) >= self.limit:
            pytest.fail(f"{key} used up its {self.limit:g}s file limit; this test did not run", pytrace=False)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item, nextitem):
        key = self._key(item)
        if key != self._file:
            self._file = key
            self.seconds.setdefault(key, 0.0)
            self._emit({"event": "start", "file": key})
        self._started = started = time.monotonic()
        self._excluded = 0.0
        self._arm(item, key)
        try:
            yield
        finally:
            self._disarm()
            used = max(0.0, time.monotonic() - started - self._excluded)
            self._started = None
            self.seconds[key] = self.seconds.get(key, 0.0) + used
            if nextitem is None or self._key(nextitem) != key:
                total = self.seconds[key]
                self._emit({"event": "end", "file": key, "seconds": round(total, 3),
                            "over_limit": bool(self.limit and total > self.limit)})
                self._file = None

    def pytest_sessionfinish(self, session, exitstatus):
        workeroutput = getattr(session.config, "workeroutput", None)
        if workeroutput is not None:
            workeroutput["flowgate_file_seconds"] = dict(self.seconds)
            return
        # A file over its limit fails the run even when each of its tests passed.
        if self.over_limit() and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        reported = (getattr(node, "workeroutput", None) or {}).get("flowgate_file_seconds") or {}
        for key, seconds in reported.items():
            self.seconds[key] = self.seconds.get(key, 0.0) + float(seconds)

    def pytest_terminal_summary(self, terminalreporter, exitstatus, config):
        if not self.seconds:
            return
        over = self.over_limit()
        limit = f"{self.limit:g}s per file" if self.limit else "no file limit"
        terminalreporter.write_sep("=", f"file times ({limit}; session preparation not counted)")
        rows = sorted(self.seconds.items(), key=lambda row: (-row[1], row[0]))
        for key, seconds in rows[:_SUMMARY_ROWS]:
            terminalreporter.write_line(f"  {seconds:8.2f}s  {key}" + ("  OVER LIMIT" if key in over else ""))
        if len(rows) > _SUMMARY_ROWS:
            terminalreporter.write_line(f"  ... and {len(rows) - _SUMMARY_ROWS} faster files")
        if over:
            terminalreporter.write_line(
                f"  {len(over)} file(s) over the limit; split them into a folder: " + ", ".join(over))


def pytest_configure(config):
    global _active
    config.addinivalue_line(
        "markers",
        f"timeout(seconds): per-test hang limit in seconds (default {TEST_TIMEOUT_ENV} or {DEFAULT_TEST_SECONDS:g}).",
    )
    if not config.pluginmanager.has_plugin(_PLUGIN_NAME):
        _active = FileWatch(config)
        config.pluginmanager.register(_active, _PLUGIN_NAME)


def pytest_unconfigure(config):
    global _active
    _active = None
