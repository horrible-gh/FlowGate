"""Static rules of the test tree. The checks live here; ``tests/architecture`` runs them.

Each check takes the tests root (``server/tests`` or a synthetic tree) and returns violations as
``"<relative path>: <rule>: <detail>"`` strings. ``testkit`` itself is not a test folder and is
exempt: it is the one place allowed to replace server attributes and to write SQL.
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

from testkit.plugin.selection import BOOT_FOLDER, EXTRA_FOLDERS, ONE_LEVEL_PACKAGES

MAX_LINES = 400
MAX_TESTS = 30
TIER_MARKERS = ("veryfast", "fast", "standard", "heavy", "slow")
AREA_MARKERS = ("area",)
HTTP_METHODS = ("get", "post", "put", "patch", "delete")
_SKIP_DIRS = {"__pycache__", ".pytest_cache", "testkit"}
_INSERT = re.compile(r"\binsert\s+(?:or\s+\w+\s+)?into\s+\w", re.IGNORECASE)
# A name segment that is a number, a split marker (``part``, ``part02``) or a card / Flow number.
_BAD_SEGMENT = re.compile(r"^(?:\d+|part\d*|[a-z]\d{2,})$")
# Calls a test file may not make, whatever name the module or the function was imported under.
FORBIDDEN_CALLS = (("time", "sleep"), ("sqlite3", "connect"))
# Receivers that are HTTP clients: the ``client`` fixture, ``api_client(...)`` and names ending in ``_client``.
_CLIENT_NAME = re.compile(r"^(?:client|http|[a-z0-9_]*_client)$")
_GIT_TIMEOUT_SECONDS = 20
_SERVER_ROOTS = ("flowgate", "routers", "config")
_CATCH_ALL = re.compile(r"/\{[^{}]+:path\}")


# ── tree walking ─────────────────────────────────────────────────────────────

def server_packages(server_dir: Path) -> list[str]:
    """Test folders the server packages require: ``<top>/<sub>``, one-level packages and ``boot``."""
    found = []
    flowgate = Path(server_dir) / "flowgate"
    for top in sorted(p for p in flowgate.iterdir() if p.is_dir() and p.name != "__pycache__"):
        if top.name == "app":
            continue   # covered by boot, together with the server entry modules
        if top.name in ONE_LEVEL_PACKAGES:
            found.append(top.name)
            continue
        for sub in sorted(p for p in top.iterdir() if p.is_dir() and p.name != "__pycache__"):
            found.append(f"{top.name}/{sub.name}")
    found.append(BOOT_FOLDER)
    return found


def structure_roots(server_dir: Path) -> list[str]:
    """Top-level folders of the test tree: the server's top packages plus the extra folders."""
    tops = {package.split("/")[0] for package in server_packages(server_dir)}
    return sorted(tops | set(EXTRA_FOLDERS))


def python_files(tests_root: Path, roots: "list[str] | None" = None) -> list[Path]:
    """Python files under the test folders of ``tests_root`` (``testkit`` and caches excluded)."""
    tests_root = Path(tests_root)
    bases = [tests_root / name for name in roots] if roots is not None else [tests_root]
    found = []
    for base in bases:
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if not _SKIP_DIRS.intersection(path.relative_to(tests_root).parts):
                found.append(path)
    return found


def collect_test_files(tests_root: Path, roots: "list[str] | None" = None) -> list[Path]:
    return [path for path in python_files(tests_root, roots) if path.name.startswith("test_")]


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))


def _rel(path: Path, tests_root: Path) -> str:
    return path.relative_to(tests_root).as_posix()


# ── per-file checks ──────────────────────────────────────────────────────────

def check_imports(path: Path, tests_root: Path, tree: ast.Module) -> list[str]:
    """A test file imports ``testkit`` and the server, never another test file."""
    problems = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                problems.append(f"line {node.lineno}: relative import")
                continue
            names = [node.module or ""]
        for name in names:
            parts = name.split(".")
            top = parts[0]
            if top == "testkit" or top in _SERVER_ROOTS:
                continue
            if any(part.startswith("test_") or part == "conftest" for part in parts):
                problems.append(f"line {node.lineno}: imports test module {name}")
            elif (top == "tests" or (Path(tests_root) / top).is_dir()
                  or (Path(tests_root) / f"{top}.py").is_file()):
                problems.append(f"line {node.lineno}: imports test tree module {name}")
    return [f"{_rel(path, tests_root)}: test-import: {problem}" for problem in dict.fromkeys(problems)]


def _server_names(tree: ast.Module) -> set[str]:
    """Names a file binds to server modules or to objects imported from them."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _SERVER_ROOTS:
                    names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in _SERVER_ROOTS:
            for alias in node.names:
                names.add(alias.asname or alias.name)
    return names


def _root_name(node) -> "str | None":
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def check_attribute_swaps(path: Path, tests_root: Path, tree: ast.Module) -> list[str]:
    """Only ``testkit/fakes`` replaces server attributes: no monkeypatch.setattr, mock.patch or assignment."""
    problems = []
    server = _server_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            module = node.module if isinstance(node, ast.ImportFrom) else None
            imported = [alias.name for alias in node.names]
            if module in ("unittest.mock", "mock") or any(name in ("unittest.mock", "mock") for name in imported):
                problems.append(f"line {node.lineno}: imports mock")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in ("setattr", "delattr"):
                problems.append(f"line {node.lineno}: {_root_name(func) or '?'}.{func.attr}()")
            elif isinstance(func, ast.Name) and func.id in ("setattr", "delattr") and node.args:
                if _root_name(node.args[0]) in server:
                    problems.append(f"line {node.lineno}: {func.id}() on a server object")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute) and _root_name(target) in server:
                    problems.append(f"line {node.lineno}: assigns {_root_name(target)}.{target.attr}")
    return [f"{_rel(path, tests_root)}: attribute-swap: {problem}" for problem in problems]


def _forbidden_bindings(tree: ast.Module) -> tuple[dict, dict]:
    """Names bound to a forbidden module (``import time as t``) and to a forbidden function
    (``from time import sleep as nap``): ``({name: module}, {name: (module, function)})``."""
    modules: dict[str, str] = {}
    functions: dict[str, tuple[str, str]] = {}
    watched = {module for module, _function in FORBIDDEN_CALLS}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in watched:
                    modules[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if (node.module, alias.name) in FORBIDDEN_CALLS:
                    functions[alias.asname or alias.name] = (node.module, alias.name)
    return modules, functions


def check_forbidden_calls(path: Path, tests_root: Path, tree: ast.Module) -> list[str]:
    """No ``time.sleep``, no direct ``sqlite3.connect`` and no INSERT statement in a test file.

    The calls are found under any import name: ``import time as t; t.sleep()``,
    ``from sqlite3 import connect as open_db; open_db()``.
    """
    problems = []
    modules, functions = _forbidden_bindings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if (node.module, alias.name) in FORBIDDEN_CALLS:
                    problems.append(f"line {node.lineno}: imports {node.module}.{alias.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            # Any use of the attribute counts, so passing ``t.sleep`` on as a value is found too.
            module = modules.get(node.value.id)
            if module and (module, node.attr) in FORBIDDEN_CALLS:
                problems.append(f"line {node.lineno}: {module}.{node.attr} (as {node.value.id}.{node.attr})")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions:
            module, function = functions[node.func.id]
            problems.append(f"line {node.lineno}: {module}.{function}() (as {node.func.id}())")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _INSERT.search(node.value):
            problems.append(f"line {node.lineno}: INSERT statement")
    return [f"{_rel(path, tests_root)}: forbidden-call: {problem}" for problem in dict.fromkeys(problems)]


def check_markers(path: Path, tests_root: Path, tree: ast.Module) -> list[str]:
    """No tier marker and no area marker: the folder is the area and there are no tiers."""
    problems = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr in TIER_MARKERS + AREA_MARKERS
                and isinstance(node.value, ast.Attribute) and node.value.attr == "mark"):
            problems.append(f"line {node.lineno}: pytest.mark.{node.attr}")
    return [f"{_rel(path, tests_root)}: marker: {problem}" for problem in problems]


def count_tests(tree: ast.Module) -> int:
    """Test functions pytest collects from the module; a parametrized test counts once."""
    count = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            count += 1
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            count += sum(1 for child in node.body
                         if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test"))
    return count


def check_size(path: Path, tests_root: Path, tree: ast.Module) -> list[str]:
    """At most 400 lines and 30 tests per file; a larger file is split into a folder."""
    problems = []
    lines = len(path.read_text(encoding="utf-8-sig").splitlines())
    if lines > MAX_LINES:
        problems.append(f"{lines} lines > {MAX_LINES}")
    tests = count_tests(tree)
    if tests > MAX_TESTS:
        problems.append(f"{tests} tests > {MAX_TESTS}")
    return [f"{_rel(path, tests_root)}: size: {problem}" for problem in problems]


def check_name(path: Path, tests_root: Path) -> list[str]:
    """No number and no ``_part`` (with or without a counter) in a test file name or a folder name."""
    problems = []
    relative = path.relative_to(tests_root)
    for part in (*relative.parts[:-1], path.stem):
        bad = [segment for segment in part.lower().split("_") if _BAD_SEGMENT.match(segment)]
        if bad:
            problems.append(f"{part}: {', '.join(bad)}")
    return [f"{_rel(path, tests_root)}: name: {problem}" for problem in problems]


def check_split_leftover(path: Path, tests_root: Path) -> list[str]:
    """After a split (``test_run_stop.py`` -> ``run_stop/``) the original file must be gone."""
    folder = path.with_name(path.stem[len("test_"):])
    if path.stem.startswith("test_") and folder.is_dir():
        return [f"{_rel(path, tests_root)}: split-leftover: {folder.name}/ exists next to the file"]
    return []


def check_tree(tests_root: Path, roots: "list[str] | None" = None) -> list[str]:
    """Every per-file rule over the test folders of ``tests_root``."""
    tests_root = Path(tests_root)
    problems = []
    for path in python_files(tests_root, roots):
        if path.name == "__init__.py":
            problems.append(f"{_rel(path, tests_root)}: package: test folders have no __init__.py")
            continue
        is_test = path.name.startswith("test_")
        if not is_test and path.name != "conftest.py":
            continue
        try:
            tree = _parse(path)
        except SyntaxError as exc:
            problems.append(f"{_rel(path, tests_root)}: syntax: {exc.msg} (line {exc.lineno})")
            continue
        problems += check_imports(path, tests_root, tree)
        problems += check_attribute_swaps(path, tests_root, tree)
        problems += check_forbidden_calls(path, tests_root, tree)
        problems += check_markers(path, tests_root, tree)
        if is_test:
            problems += check_size(path, tests_root, tree)
            problems += check_name(path, tests_root)
            problems += check_split_leftover(path, tests_root)
    return problems


TESTKIT_FOLDER = "testkit"


def check_top_folders(tests_root: Path, roots: list[str]) -> list[str]:
    """Only the structure roots and ``testkit`` sit directly under the tests root.

    ``check_tree`` walks the named roots only, so a folder outside them (an old ``modules/`` or
    ``regression/`` that a merge from an older tree brings back) would go unchecked; it is reported
    here instead. Caches (``__pycache__``) and hidden folders (``.pytest_cache``) are not counted.
    """
    tests_root = Path(tests_root)
    allowed = set(roots) | {TESTKIT_FOLDER}
    problems = []
    for path in sorted(tests_root.iterdir()):
        if not path.is_dir() or path.name == "__pycache__" or path.name.startswith("."):
            continue
        if path.name not in allowed:
            problems.append(f"{path.name}: top-folder: not a test folder of the tree; allowed are "
                            f"{', '.join(sorted(allowed))}")
    return problems



# ── coverage of server packages and routes ───────────────────────────────────

def package_file_name(package: str) -> str:
    """``flow/graph`` -> ``flow_graph`` (the allowlist file stem)."""
    return package.replace("/", "_")


def package_of_module(module_name: str) -> "str | None":
    """The server package a route handler's module belongs to, or None outside the server."""
    parts = (module_name or "").split(".")
    if parts[0] == "routers":
        return BOOT_FOLDER   # routes the server entry modules declare themselves
    if parts[0] != "flowgate" or len(parts) < 2:
        return None
    if parts[1] == "app":
        return BOOT_FOLDER
    if parts[1] in ONE_LEVEL_PACKAGES or len(parts) < 3:
        return parts[1]
    return f"{parts[1]}/{parts[2]}"


def has_tests(tests_root: Path, package: str) -> bool:
    folder = Path(tests_root) / package
    return folder.is_dir() and any(folder.rglob("test_*.py"))


def app_routes(app, context: str) -> dict[str, set[str]]:
    """``{package: {"METHOD /path"}}`` for every HTTP route of the assembled app (context prefix removed)."""
    context = (context or "").rstrip("/")
    routes: dict[str, set[str]] = {}
    for route in app.routes:
        endpoint, methods, path = (getattr(route, name, None) for name in ("endpoint", "methods", "path"))
        if endpoint is None or not methods or not path:
            continue
        package = package_of_module(getattr(endpoint, "__module__", ""))
        if package is None:
            continue
        if context and path.startswith(context + "/"):
            path = path[len(context):]
        if _CATCH_ALL.fullmatch(path):
            continue   # the static client fallback serves files; it has no API contract
        for method in sorted(set(methods) - {"HEAD", "OPTIONS"}):
            routes.setdefault(package, set()).add(f"{method} {path}")
    return routes


def _literal_path(node) -> "str | None":
    """A string argument as written; an f-string placeholder becomes one unknown path segment part."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append("\0")
        return "".join(parts)
    return None


def _receiver_root(node) -> "str | None":
    """The name a call chain starts from: ``api_client(user).get`` -> ``api_client``."""
    while isinstance(node, (ast.Attribute, ast.Call, ast.Await)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _http_request(node) -> "tuple[str, str] | None":
    """``(METHOD, path)`` when ``node`` is ``<client>.<method>("/path", ...)`` on an HTTP client."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args):
        return None
    if not _CLIENT_NAME.match(_receiver_root(node.func.value) or ""):
        return None   # ``data.get("/auth/me")`` on a dict is not a request
    method, argument = node.func.attr, node.args[0]
    if method == "request" and len(node.args) > 1:
        method, argument = (_literal_path(node.args[0]) or "").lower(), node.args[1]
    literal = _literal_path(argument)
    if method not in HTTP_METHODS or not literal or not literal.startswith("/"):
        return None
    return method.upper(), literal.split("?", 1)[0]


def _checked_names(function) -> set[str]:
    """Names a test verifies: read inside an ``assert`` or handed to an ``assert_*`` / ``expect_*`` helper."""
    names = set()
    for node in ast.walk(function):
        checked = []
        if isinstance(node, ast.Assert):
            checked = [node.test]
        elif isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if called.startswith(("assert_", "expect_")):
                checked = [*node.args, *(keyword.value for keyword in node.keywords)]
        for expression in checked:
            names.update(child.id for child in ast.walk(expression) if isinstance(child, ast.Name))
    return names


def _response_is_checked(call, parents: dict, checked: set[str]) -> bool:
    """True when the response of ``call`` reaches an assertion, directly or through the name it is bound to."""
    node = call
    while node in parents:
        parent = parents[node]
        if isinstance(parent, ast.Assert):
            return True
        if isinstance(parent, ast.Call) and node in (*parent.args, *(k.value for k in parent.keywords)):
            called = parent.func.attr if isinstance(parent.func, ast.Attribute) else getattr(parent.func, "id", "")
            if called.startswith(("assert_", "expect_")):
                return True
        if isinstance(parent, ast.NamedExpr) and isinstance(parent.target, ast.Name):
            return parent.target.id in checked
        if isinstance(parent, (ast.Assign, ast.AnnAssign)):
            targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            bound = {child.id for target in targets for child in ast.walk(target) if isinstance(child, ast.Name)}
            return bool(bound & checked)
        if isinstance(parent, ast.stmt):
            return False   # a bare expression, a return, ...: the response is dropped
        node = parent
    return False


def contract_calls(tests_root: Path, roots: "list[str] | None" = None) -> set[tuple[str, str]]:
    """``(METHOD, path)`` of the requests the test files make *and verify*.

    A request counts as a contract test only when it is made in a test function on an HTTP client
    (``client``, ``api_client(...)``, ``*_client``) and its response is asserted. A lookup on some
    other object and a request whose response is thrown away do not count.
    """
    calls = set()
    for path in collect_test_files(tests_root, roots):
        try:
            tree = _parse(path)
        except SyntaxError:
            continue
        for function in ast.walk(tree):
            if not (isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and function.name.startswith("test")):
                continue
            parents = {child: parent for parent in ast.walk(function) for child in ast.iter_child_nodes(parent)}
            checked = _checked_names(function)
            for node in ast.walk(function):
                request = _http_request(node)
                if request and _response_is_checked(node, parents, checked):
                    calls.add(request)
    return calls


def _route_pattern(path: str) -> "re.Pattern[str]":
    pattern = ""
    for piece in re.split(r"(\{[^{}]*\})", path):
        if piece.startswith("{") and piece.endswith("}"):
            pattern += ".+" if piece[1:-1].endswith(":path") else "[^/]+"
        else:
            pattern += re.escape(piece)
    return re.compile(pattern)


def route_is_called(route: str, calls: set[tuple[str, str]], context: str = "") -> bool:
    """True when a verified request covers the route: same method and a path the route template matches."""
    method, path = route.split(" ", 1)
    pattern = _route_pattern(path)
    context = (context or "").rstrip("/")
    for called_method, called_path in calls:
        if called_method != method:
            continue
        if context and called_path.startswith(context + "/"):
            called_path = called_path[len(context):]
        if pattern.fullmatch(called_path.replace("\0", "x")):
            return True
    return False


class Allowlist:
    """One package's gaps: ``folder`` (no test folder yet) and ``route METHOD /path`` lines.

    ``# ceiling: N`` caps the number of entries. The list only shrinks: compared with the earlier
    version of the file (:func:`previous_allowlist_text`) it may not gain an entry or raise the ceiling.
    """

    def __init__(self, path: "Path | None" = None, text: "str | None" = None):
        self.path = Path(path) if path is not None else None
        self.ceiling: "int | None" = None
        self.folder = False
        self.routes: set[str] = set()
        self.errors: list[str] = []
        if text is None:
            if self.path is None or not self.path.is_file():
                return
            text = self.path.read_text(encoding="utf-8")
        for number, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                match = re.fullmatch(r"#\s*ceiling:\s*(\d+)", line)
                if match:
                    self.ceiling = int(match.group(1))
                continue
            if line == "folder":
                self.folder = True
            elif line.startswith("route ") and len(line.split(" ")) == 3:
                if line[len("route "):] in self.routes:
                    self.errors.append(f"line {number}: duplicate entry")
                self.routes.add(line[len("route "):])
            else:
                self.errors.append(f"line {number}: not 'folder' or 'route METHOD /path'")

    @property
    def size(self) -> int:
        return len(self.routes) + int(self.folder)

    @property
    def entries(self) -> set[str]:
        return {f"route {route}" for route in self.routes} | ({"folder"} if self.folder else set())


def previous_allowlist_text(path: Path, base_ref: "str | None" = None) -> "str | None":
    """The allowlist file as committed at ``base_ref`` (default ``HEAD``), or None.

    None means there is nothing to compare with: the file is new at that commit (creating a list
    is the one moment entries may appear), or the tree is not a git checkout. ``base_ref`` comes
    from ``FLOWGATE_ALLOWLIST_BASE`` in CI, where the working tree already equals ``HEAD``.
    """
    path = Path(path).resolve()
    if shutil.which("git") is None:
        return None
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(path.parent),
                             capture_output=True, text=True, timeout=_GIT_TIMEOUT_SECONDS)
        if top.returncode != 0:
            return None
        relative = path.relative_to(Path(top.stdout.strip()).resolve()).as_posix()
        shown = subprocess.run(["git", "show", f"{base_ref or 'HEAD'}:{relative}"], cwd=str(path.parent),
                               capture_output=True, timeout=_GIT_TIMEOUT_SECONDS)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if shown.returncode != 0:
        return None
    return shown.stdout.decode("utf-8", errors="replace")


def allowlist_growth(current: Allowlist, previous_text: "str | None") -> list[str]:
    """What ``current`` gained over the earlier version of the file: new entries, a higher ceiling."""
    if previous_text is None:
        return []
    previous = Allowlist(text=previous_text)
    lines = [f"! new exception '{entry}': the list may only shrink; write the test instead"
             for entry in sorted(current.entries - previous.entries)]
    if previous.ceiling is not None and current.ceiling is not None and current.ceiling > previous.ceiling:
        lines.append(f"! ceiling raised from {previous.ceiling} to {current.ceiling}: the list may only shrink")
    return lines


def coverage_gaps(tests_root: Path, server_dir: Path, routes: dict[str, set[str]],
                  context: str = "", roots: "list[str] | None" = None) -> dict[str, dict]:
    """Per package: the test folder gap and the routes no test requests and verifies."""
    calls = contract_calls(tests_root, roots)
    gaps = {}
    for package in server_packages(server_dir):
        gaps[package] = {
            "folder": not has_tests(tests_root, package),
            "routes": {route for route in routes.get(package, set()) if not route_is_called(route, calls, context)},
        }
    return gaps


def package_allowlist_problems(allowlist_dir: Path, package: str, gap: dict,
                               previous_text: "str | None" = None) -> list[str]:
    """Differences between one package's real gaps and its allowlist file: lines to add (+) or remove (-).

    ``previous_text`` is the earlier version of the file; an entry it does not have is a new
    exception and is reported even when the entry count and the ceiling still fit.
    """
    allowed = Allowlist(Path(allowlist_dir) / f"{package_file_name(package)}.txt")
    lines = [f"! {error}" for error in allowed.errors]
    if gap["folder"] and not allowed.folder:
        lines.append("+ folder")
    if allowed.folder and not gap["folder"]:
        lines.append("- folder")
    lines += [f"+ route {route}" for route in sorted(gap["routes"] - allowed.routes)]
    lines += [f"- route {route}" for route in sorted(allowed.routes - gap["routes"])]
    if allowed.size and allowed.ceiling is None:
        lines.append("! missing '# ceiling: N' line")
    elif allowed.ceiling is not None and allowed.size > allowed.ceiling:
        lines.append(f"! {allowed.size} entries exceed the ceiling {allowed.ceiling}: the list may only shrink")
    return lines + allowlist_growth(allowed, previous_text)


def stray_allowlist_files(allowlist_dir: Path, packages: list[str]) -> list[str]:
    """Allowlist files that belong to no server package."""
    expected = {f"{package_file_name(package)}.txt" for package in packages}
    allowlist_dir = Path(allowlist_dir)
    if not allowlist_dir.is_dir():
        return []
    return [path.name for path in sorted(allowlist_dir.glob("*.txt")) if path.name not in expected]
