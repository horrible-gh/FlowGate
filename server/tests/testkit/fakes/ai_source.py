"""Source package stand-in: a folder that cannot be removed.

It replaces one call of the server for the length of a test and puts the original back afterwards.
A conftest imports the fixture (``from testkit.fakes.ai_source import locked_folders``).

    locked_folders.lock()             # removing an empty folder fails the way a held lock does
"""
from __future__ import annotations

import errno
from pathlib import Path

import pytest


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
