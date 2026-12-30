"""The help site: which address opens it, and the built files this server shows and hands out.

``base_url`` is the only place that decides the address: the API that answers it and the ``/help/``
pages of ``routers.main`` both ask here. The build (``manual/dist``) and the settings are looked at
on every call, so a build or a save made after the start applies without a restart.
"""
from __future__ import annotations

import io
import os
import re
import zipfile
from pathlib import Path

from flowgate.account.settings.system import runtime_values as _values

BASE_PATH = "/help/"
# manual/dist at the top of the repository, found from this file so the working directory does not matter.
DIST_DIR = Path(__file__).resolve().parents[5] / "manual" / "dist"


def location() -> str:
    """``internal`` or ``external``; the default when nothing usable is saved."""
    spec = _values.SPECS["help_location"]
    saved = _values.stored_text("help_location")
    return saved if saved in spec.choices else spec.default


def url() -> str:
    """The saved address of an external help site, or '' when nothing usable is saved."""
    try:
        return _values.canonical("help_url", _values.stored_text("help_url"))
    except _values.InvalidValue:
        return ""


def base_url() -> str:
    """The address every help page is below. Always ends with ``/``."""
    address = url() if location() == "external" else ""
    return address or BASE_PATH


def _is_file_of(root: str, path: str) -> bool:
    """True when ``path`` is a file that really lies below ``root`` (a real path): a link may not leave it."""
    return os.path.isfile(path) and os.path.realpath(path).startswith(root + os.sep)


def is_built(dist: str | Path) -> bool:
    """True when ``dist`` has a start page of its own. The zip and ``/help/`` leave out a link to elsewhere."""
    root = os.path.realpath(dist)
    return _is_file_of(root, os.path.join(root, "index.html"))


def archive_name(app_version: str) -> str:
    return f"flowgate-help-v{re.sub(r'[^0-9A-Za-z._+-]', '_', app_version)}.zip"


def archive(dist: str | Path) -> bytes:
    """The files of ``dist`` as a zip, with ``index.html`` at its top. A link that leaves ``dist`` is left out."""
    root = os.path.realpath(dist)
    buffer = io.BytesIO()
    # A build step may set file times to 1970, which a zip cannot hold; they are then moved to 1980.
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as packed:
        for folder, subfolders, names in os.walk(root):
            subfolders.sort()
            for name in sorted(names):
                path = os.path.join(folder, name)
                if _is_file_of(root, path):
                    packed.write(path, os.path.relpath(path, root))
    return buffer.getvalue()
