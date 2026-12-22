"""Capture exclusion policy of the source fingerprint."""
from __future__ import annotations

# Capture copy policy (source fingerprint) is deliberately narrower than the TR
# change-list debris policy: dot-prefixed source such as .github remains source, while known
# VCS/tool/build trees do not.
EXCLUDED_DIR_NAMES = frozenset({
    ".git", ".hg", ".svn",
    "node_modules", ".venv", "venv", "env", "site-packages",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox",
    ".cache", ".parcel-cache", ".turbo",
    "build", "dist", "htmlcov", "coverage", "coverage_html_report",
    "tmp", "temp",
})
EXCLUDED_FILE_NAMES = frozenset({".coverage"})
EXCLUDED_DIR_PREFIXES = (".test-tmp", "pytest-cache-files-")
