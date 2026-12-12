"""Storage folder: every test gets its own root outside the repository."""
from __future__ import annotations

import pytest

STORAGE_ENV = "FLOWGATE_STORAGE_DIR"


@pytest.fixture
def storage_root(tmp_path, monkeypatch):
    """A per-test storage root; the server resolves it through ``FLOWGATE_STORAGE_DIR``."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setenv(STORAGE_ENV, str(root))
    return root
