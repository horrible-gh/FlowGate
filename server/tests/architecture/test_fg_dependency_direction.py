"""Dependency rules left after the legacy tree moved into ``flowgate``.

The legacy ``server/modules`` tree and the v0.2 application package used to be two trees
with a one-way rule between them. The move put every legacy module under
``server/flowgate`` (one tree), so the rule now reads:

* the removed ``server/modules`` tree stays removed and no ``flowgate`` module imports
  ``modules.*`` (by text or by the parsed import graph);
* ``chat_run_hooks`` -- the ports the composition root registers -- still imports only the
  standard library;
* ``import flowgate`` resolves to ``server/flowgate`` -- not to anything under tests/
  (the test package layout must not shadow the application package).

Pure text / import checks: fast tier.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

SERVER_DIR = Path(__file__).resolve().parents[2]
FLOWGATE_DIR = SERVER_DIR / "flowgate"
CHAT_SESSION_DIR = FLOWGATE_DIR / "interaction" / "chat" / "session"
CHAT_RUN_HOOKS = FLOWGATE_DIR / "ai" / "invoke" / "chat_run_hooks.py"
TESTS_DIR = SERVER_DIR / "tests"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

_IMPORT_TEXT = re.compile(r"^\s*(?:import\s+modules\b|from\s+modules(?:\.|\s+import\b))", re.MULTILINE)


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def test_the_legacy_tree_is_gone():
    assert not (SERVER_DIR / "modules").exists(), "server/modules was retired by the move into server/flowgate"


def test_flowgate_never_imports_the_legacy_tree_by_text():
    offenders = []
    for path in _python_files(FLOWGATE_DIR):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for match in _IMPORT_TEXT.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(SERVER_DIR).as_posix()}:{line}: {match.group(0).strip()}")
    assert offenders == [], "flowgate must not import the retired modules tree:\n" + "\n".join(offenders)


def test_flowgate_never_imports_the_legacy_tree_by_ast():
    """The same rule on the parsed import graph (catches `import modules.x as y` too)."""
    offenders = []
    for path in _python_files(FLOWGATE_DIR):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            if any(name == "modules" or name.startswith("modules.") for name in names):
                offenders.append(f"{path.relative_to(SERVER_DIR).as_posix()}:{node.lineno}")
    assert offenders == []


def test_the_scan_really_covers_the_moved_legacy_modules():
    files = _python_files(FLOWGATE_DIR)
    assert len(files) > 800
    assert CHAT_RUN_HOOKS in files
    assert FLOWGATE_DIR / "ai" / "invoke" / "engine" / "worker.py" in files


def test_flowgate_resolves_to_the_application_package():
    import flowgate
    import flowgate.interaction.chat.session

    assert Path(flowgate.__file__).resolve().parent == FLOWGATE_DIR.resolve()
    assert Path(flowgate.interaction.chat.session.__file__).resolve().parent == CHAT_SESSION_DIR.resolve()


def test_tests_root_has_no_flat_flowgate_module_or_package_initializer():
    assert not (TESTS_DIR / "flowgate.py").exists()
    assert not (TESTS_DIR / "__init__.py").exists(), "tests/ must stay a flat rootdir (prepend import mode)"


def test_flowgate_has_no_version_namespace_and_the_designed_modules():
    assert not (FLOWGATE_DIR / "v02").exists()
    expected = {"__init__", "contracts", "routes", "chats", "commands", "command_policy", "activity",
                "run_changes", "repository", "integration", "legacy_adapter"}
    present = {p.stem for p in CHAT_SESSION_DIR.glob("*.py")}
    assert expected <= present


def test_no_flowgate_module_imports_the_legacy_tree_at_module_level():
    """The adapter, the storage layer and the hook registration in integration were the only
    module-level importers of the legacy tree; with the tree gone, none is left."""
    offenders = []
    for path in _python_files(FLOWGATE_DIR):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("modules."):
                offenders.append(f"{path.relative_to(SERVER_DIR).as_posix()}:{node.lineno}")
    assert offenders == []


def test_chat_run_hooks_imports_only_the_standard_library():
    tree = ast.parse(CHAT_RUN_HOOKS.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "logging", "threading", "typing"}
