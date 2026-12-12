"""Root conftest: plugin registration and environment defaults only.

Fixtures, run rules and data builders live in ``testkit`` (see testkit/README.md).
"""
import importlib.util
import os
import sys
from pathlib import Path

# Read by the server at import time, so they are set before any test module is collected.
_ENV_DEFAULTS = {
    "TESTING": "1",
    "SECRET_KEY": "test-secret-key-for-testing-only-32c",
    "ALLOWED_ORIGIN": "http://localhost",
    "CONTEXT": "/flowgate",
    "DB_TYPE": "sqlite3",
    # One client address issues every request of a run; the product default is 100/hour.
    "RATE_LIMIT_DEFAULT": "1000000/minute",
    # Git must fail instead of waiting for a console.
    "GIT_ASK_YESNO": "false",
    "GIT_TERMINAL_PROMPT": "0",
    # A failing remote git command is retried; keep the tries, drop the waits.
    "FLOWGATE_GIT_REMOTE_RETRY_DELAYS": "0,0",
    # pymysql reads the user name at import time; a Self-check host may export none.
    "USERNAME": "flowgate-test",
    # Worker tokens are hashed with the active pepper; a test host has no .env to supply one.
    "FLOWGATE_TOKEN_PEPPER_ACTIVE_ID": "test",
    "FLOWGATE_TOKEN_PEPPER_test": "test-token-pepper-for-testing-only",
}
for _name, _value in _ENV_DEFAULTS.items():
    os.environ.setdefault(_name, _value)

# ``testkit`` is registered by its location: no folder of the test tree joins the import path,
# so a test file can import ``testkit`` but never another test file.
if "testkit" not in sys.modules:
    _folder = Path(__file__).resolve().parent / "testkit"
    _spec = importlib.util.spec_from_file_location(
        "testkit", _folder / "__init__.py", submodule_search_locations=[str(_folder)])
    sys.modules["testkit"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["testkit"])

pytest_plugins = ["testkit.plugin"]
