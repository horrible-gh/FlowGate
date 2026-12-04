"""F130: the whole server app must load — every route classified in the access inventory.

The 0130 personal local API change added ``POST /me/ai-providers/{provider_id}/test-provider``
without an access_inventory.json entry. Unit tests that mount single routers passed, yet the real
server stopped at import (``RuntimeError: Unclassified access routes``) and the test server
returned 502. This test imports ``routers.main`` in a fresh interpreter, exactly as uvicorn does,
so a missing classification fails here instead of on the test server.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parents[3]


def _import_app_in_fresh_interpreter():
    env = dict(os.environ)
    env.setdefault("TESTING", "1")
    env.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
    env.setdefault("DB_TYPE", "sqlite")
    env.setdefault("CONTEXT", "/flowgate")
    env.setdefault("ALLOWED_ORIGIN", "")
    code = (
        "import routers.main as m\n"
        "from fastapi.routing import APIRoute\n"
        "print('routes', sum(1 for r in m.app.routes if isinstance(r, APIRoute)))\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code], cwd=str(_SERVER_DIR), env=env,
        capture_output=True, text=True, timeout=110,
    )


def test_server_app_imports_with_every_route_classified():
    result = _import_app_in_fresh_interpreter()
    assert result.returncode == 0, result.stderr[-4000:]
    assert "Unclassified access routes" not in result.stderr
    assert result.stdout.strip().startswith("routes ")


def test_personal_test_provider_route_is_authenticated_in_inventory():
    from flowgate.account.identity.auth.access_boundary import INVENTORY

    assert INVENTORY["POST /api/v1/me/ai-providers/{provider_id}/test-provider"] == "authenticated"


def test_every_ai_settings_route_is_classified():
    from fastapi.routing import APIRoute

    from flowgate.account.identity.auth.access_boundary import INVENTORY
    from flowgate.account.settings.ai.routes import router

    missing = [
        method + " /api/v1" + route.path
        for route in router.routes if isinstance(route, APIRoute)
        for method in sorted(route.methods)
        if method + " /api/v1" + route.path not in INVENTORY
    ]
    assert missing == []
