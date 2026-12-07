"""Source package stand-ins: a folder removal that fails, and a folder that cannot be removed.

Both replace one call of the server for the length of a test and put the original back afterwards.
A conftest imports the fixtures (``from testkit.fakes.ai_source import tree_removal, locked_folders``).

    tree_removal.fails()              # the next folder deletions stop with a permission error
    tree_removal.fails(partly=True)   # ... after taking away the snapshot's manifest and README
    tree_removal.works()              # deletions run again
    tree_removal.holds()              # a deletion stops inside until ``release()`` (a cleanup in flight)
    in_background(fn, *args)          # run a call in a thread; ``.join()`` returns its result
    locked_folders.lock()             # removing an empty folder fails the way a held lock does
"""
from __future__ import annotations

import errno
import threading
from pathlib import Path

import pytest


class TreeRemoval:
    """Snapshot folder deletion (``filesystem.remove_managed_tree``) that can be made to fail."""

    def __init__(self, original):
        self._original = original
        self.failing = False
        self.partly = False
        self.targets: list[str] = []
        self.holding = False
        self._entered = threading.Event()
        self._released = threading.Event()

    def fails(self, *, partly: bool = False) -> "TreeRemoval":
        self.failing, self.partly = True, partly
        return self

    def works(self) -> "TreeRemoval":
        self.failing = False
        return self

    def holds(self) -> "TreeRemoval":
        self.holding = True
        return self

    def wait_entered(self, timeout: float = 5.0) -> None:
        assert self._entered.wait(timeout), "no folder deletion started"

    def release(self) -> None:
        self.holding = False
        self._released.set()

    def __call__(self, target, allowed_root, **kwargs):
        self.targets.append(Path(target).name)
        if self.holding:
            self._entered.set()
            self._released.wait(10.0)
        if self.failing:
            if self.partly:
                for name in ("snapshot.json", "README.md"):
                    (Path(target) / name).unlink(missing_ok=True)
            raise PermissionError(errno.EACCES, "access denied", str(target))
        return self._original(target, allowed_root, **kwargs)


@pytest.fixture
def tree_removal():
    from flowgate.infra.storage import filesystem

    fake = TreeRemoval(filesystem.remove_managed_tree)
    filesystem.remove_managed_tree = fake
    try:
        yield fake
    finally:
        filesystem.remove_managed_tree = fake._original


class LockedFolders:
    """``Path.rmdir`` that fails while locked: an empty folder some process still holds."""

    def __init__(self, original):
        self._original = original
        self.locked = False

    def lock(self) -> "LockedFolders":
        self.locked = True
        return self

    def __call__(self, path):
        if self.locked:
            raise PermissionError(errno.EBUSY, "folder is in use", str(path))
        return self._original(path)


@pytest.fixture
def locked_folders():
    original = Path.rmdir
    fake = LockedFolders(original)
    Path.rmdir = lambda self: fake(self) if fake.locked else original(self)
    try:
        yield fake
    finally:
        Path.rmdir = original


class Background:
    """A call running in its own thread; ``join`` waits for it and returns its result or raises its error."""

    def __init__(self, fn, *args, **kwargs):
        self._outcome: dict = {}
        self._thread = threading.Thread(target=self._run, args=(fn, args, kwargs), daemon=True)
        self._thread.start()

    def _run(self, fn, args, kwargs) -> None:
        try:
            self._outcome["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # handed back to the caller of join()
            self._outcome["error"] = exc

    def join(self, timeout: float = 10.0):
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "the background call did not finish"
        if "error" in self._outcome:
            raise self._outcome["error"]
        return self._outcome.get("value")


def in_background(fn, *args, **kwargs) -> Background:
    return Background(fn, *args, **kwargs)
