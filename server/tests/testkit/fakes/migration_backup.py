"""Another backup call that takes the temporary name of a SQLite backup the moment that name is free."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

THEIRS = "made by another"


@pytest.fixture
def taken_after_removal(monkeypatch):
    """``taken_after_removal(partial)``: publishing adds a second name (as on Linux and macOS), and the other call
    writes its journal once ``partial`` is removed. Gives the path of that journal."""
    from db_migration import backup

    unlink = Path.unlink

    def arm(partial: Path) -> Path:
        journal = Path(f"{partial}-journal")

        def removed_and_taken(self, *args, **kwargs):
            unlink(self, *args, **kwargs)
            if self == partial:
                journal.write_text(THEIRS, encoding="utf-8")

        monkeypatch.setattr(backup, "_MOVES", False)
        monkeypatch.setattr(Path, "unlink", removed_and_taken)
        return journal

    return arm


@pytest.fixture
def taken_after_rename(monkeypatch):
    """``taken_after_rename(partial)``: publishing renames ``partial`` away (as on Windows), and the other call
    makes that file and its journal at once. Gives the paths of both."""
    from db_migration import backup

    def arm(partial: Path) -> list[Path]:
        theirs = [partial, Path(f"{partial}-journal")]

        def renamed_and_taken(own, saved):
            os.rename(own, saved)
            for file in theirs:
                file.write_text(THEIRS, encoding="utf-8")

        monkeypatch.setattr(backup, "_MOVES", True)
        monkeypatch.setattr(backup, "_publish", renamed_and_taken)
        return theirs

    return arm
