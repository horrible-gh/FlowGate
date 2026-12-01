"""every facade-attribute patch a test in
this corpus performs on `git_service.<name>` must actually be reachable from inside the
`git/` package -- not shadowed by a module that bound its own early copy at import time,
and not read as a bare name inside the very module that defines it.

Two failure modes share one root cause (the design's split turned one `git_service.py`
module into a facade + a dozen `git/*.py` modules, and only call sites written as
`_gs.<name>` still see a later `setattr(git_service, "<name>", fake)`):

  * **B-1 (early binding).** A `git/*.py` module does
    ``from .other_module import <name>`` at its own top level. That import runs once,
    at package-import time, and binds `<name>` in the importing module's own
    `__dict__` -- a patch on `git_service.<name>` afterwards never touches that copy.

  * **B-2 (bare self-reference).** A `git/*.py` module defines `<name>` itself
    (`def`/`class`/top-level assignment) and some other function in the *same* module
    calls it back as a bare name instead of `_gs.<name>`. Before the module was split
    out of `git_service.py`, every such call WAS a `git_service.__dict__` lookup (there
    was only one module), so a patch on the facade reached it. After the split, the
    bare name resolves to the module's own `__dict__` instead, and the patch is quietly
    ignored.

This file makes both modes mechanical instead of asserted in prose (the review's
one-off scan, generalized): it collects, by AST, every name any test in
`server/tests/**/*.py` actually patches on some alias of `git_service` (patch-form A),
collects every `git/*.py` module's early-bound imports (B-1) and its own bare
self-references (B-2), and fails loudly -- naming the exact symbol and every file:line
involved -- the moment a future edit reintroduces either shape for a name some test
relies on the facade seam for.

Design choices carried over from the model for this pattern, `server/tests/
test_ai_invoke_svc_seam_scope_0501.py`:
  1. The `git/*.py` module list comes from a glob, not a hardcoded tuple -- a future
     split must not have to remember to add itself to a test's private list.
  2. Patch detection is alias-agnostic -- `monkeypatch.setattr(gs, ...)`,
     `setattr(svc, ...)` and `patch.object(git_service, ...)` are the same patch
     regardless of the local name a test file imported `git_service` under.
scans with regex; this file scans with `ast` instead, because B-1/B-2 need real
scope information (module-top-level vs. nested, Load vs. Store context, a function's
default-value sub-expressions vs. its body) that a line-oriented regex cannot see
reliably.
"""
from __future__ import annotations

import ast
from pathlib import Path

_SERVER_DIR = Path(__file__).resolve().parents[2]
_FLOWGATE_DIR = _SERVER_DIR / "flowgate"
# The former flat `git/` package, now split over these four directories. They hold
# exactly its modules, plus the facade itself (excluded below) and package initializers.
_GIT_PKG_DIRS = (
    _FLOWGATE_DIR / "infra" / "git",
    _FLOWGATE_DIR / "delivery" / "gate" / "merge",
    _FLOWGATE_DIR / "delivery" / "gate" / "publish",
    _FLOWGATE_DIR / "delivery" / "gate" / "jobs",
)
_FACADE_PATH = _FLOWGATE_DIR / "delivery" / "gate" / "merge" / "review.py"
_TESTS_DIR = _SERVER_DIR / "tests"

# Physical module list, globbed rather than hardcoded (design choice 1 above).
# git_service.py itself (the facade) is not a target: patching its own __dict__ is
# exactly what a facade-attribute patch already changes, so it can never be "unreached".
_GIT_MODULE_PATHS = tuple(
    sorted(
        p
        for root in _GIT_PKG_DIRS
        for p in root.rglob("*.py")
        if p.stem != "__init__" and p != _FACADE_PATH and "__pycache__" not in p.parts
    )
)

_FACADE_DOTTED_PREFIX = "flowgate.delivery.gate.merge.review."


# A: names patched by tests.

def _git_service_aliases(tree: ast.AST) -> set[str]:
    """Every local name this file's imports bind to the `git_service` module.

    Walks the whole tree (not just the top level) because several test files import
    `git_service` lazily inside a fixture or test function rather than at module scope.
    """
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name == "flowgate.delivery.gate.merge.review" or name.endswith(
                    ".git_service"
                ):
                    aliases.add(alias.asname or name.rsplit(".", 1)[-1])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if node.module == "flowgate.delivery.gate.merge" and alias.name == "review":
                    aliases.add(alias.asname or "review")
    return aliases


def _is_setattr_delattr_call(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id in ("setattr", "delattr")
    if isinstance(func, ast.Attribute):
        return func.attr in ("setattr", "delattr")
    return False


def _is_patch_object_call(func: ast.expr) -> bool:
    # Matches `patch.object(...)` and `mock.patch.object(...)` (and any other alias
    # chain that ends in `.patch.object(...)`), not just the literal spelling `patch`.
    if not (isinstance(func, ast.Attribute) and func.attr == "object"):
        return False
    value = func.value
    if isinstance(value, ast.Name):
        return value.id == "patch"
    if isinstance(value, ast.Attribute):
        return value.attr == "patch"
    return False


def _scan_test_source(label: str, source: str) -> tuple[set[str], dict, list]:
    """Patch-form A for one test file's source text.

    Returns (patched_names, sites, unresolved):
      * patched_names -- every name this file patches on a `git_service` alias.
      * sites -- name -> [(label, lineno), ...], every call/assignment site that
        patched it (for failure-message provenance).
      * unresolved -- [(label, lineno), ...] dynamic patches this scanner cannot
        resolve to a literal name (§3.4.1: first arg is an alias, second is not a
        string constant) -- these must total 0 in the real corpus, or the scan itself
        is silently blind to whatever they do.
    """
    tree = ast.parse(source, filename=label)
    aliases = _git_service_aliases(tree)

    patched: set[str] = set()
    sites: dict = {}
    unresolved: list = []

    def _record(name: str, lineno: int) -> None:
        patched.add(name)
        sites.setdefault(name, []).append((label, lineno))

    if not aliases:
        return patched, sites, unresolved

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                (_is_setattr_delattr_call(func) or _is_patch_object_call(func))
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id in aliases
            ):
                if (
                    len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                ):
                    _record(node.args[1].value, node.lineno)
                else:
                    unresolved.append((label, node.lineno))
            # Form 2: a bare dotted-string patch target, e.g.
            # mock.patch("flowgate.delivery.gate.merge.review._run_git"), decorator
            # form included (ast.walk descends into decorator_list). Alias-independent
            # by design -- the string names the facade module directly.
            if node.args and isinstance(node.args[0], ast.Constant):
                value = node.args[0].value
                if isinstance(value, str) and value.startswith(_FACADE_DOTTED_PREFIX):
                    rest = value[len(_FACADE_DOTTED_PREFIX):]
                    if rest and "." not in rest:
                        _record(rest, node.lineno)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id in aliases
                ):
                    _record(target.attr, node.lineno)

    return patched, sites, unresolved


def _scan_test_corpus() -> tuple[set[str], dict, list]:
    patched: set[str] = set()
    sites: dict = {}
    unresolved: list = []
    for path in sorted(_TESTS_DIR.glob("**/*.py")):
        # utf-8-sig: a handful of files in this corpus carry a BOM: ast.parse rejects
        # a bare utf-8 decode of those ("invalid non-printable character U+FEFF") even
        # though they are otherwise ordinary UTF-8 source.
        source = path.read_text(encoding="utf-8-sig")
        label = str(path.relative_to(_SERVER_DIR))
        file_patched, file_sites, file_unresolved = _scan_test_source(label, source)
        patched |= file_patched
        for name, locations in file_sites.items():
            sites.setdefault(name, []).extend(locations)
        unresolved.extend(file_unresolved)
    return patched, sites, unresolved


def _scan_operational_source(label: str, source: str) -> tuple[set[str], dict, list]:
    tree = ast.parse(source, filename=label)
    aliases = _git_service_aliases(tree)
    rebound, sites, unresolved = set(), {}, []

    def _record(name: str, lineno: int) -> None:
        # The archive extension also stores installation metadata and original
        # callables in new private slots. Those are not rebindings of an existing
        # facade operation and therefore are outside the seam A-side.
        if name.startswith("_flowgate_git_archive_"):
            return
        rebound.add(name)
        sites.setdefault(name, []).append((label, lineno))

    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        )
        for target in targets:
            if (isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id in aliases):
                _record(target.attr, node.lineno)
        if (isinstance(node, ast.Call)
                and _is_setattr_delattr_call(node.func)
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id in aliases):
            if (len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)):
                _record(node.args[1].value, node.lineno)
            else:
                unresolved.append((label, node.lineno))
    return rebound, sites, unresolved


def _scan_operational_modules() -> tuple[set[str], dict, list]:
    rebound, sites, unresolved = set(), {}, []
    for path in sorted(_FLOWGATE_DIR.glob("**/*.py")):
        label = str(path.relative_to(_SERVER_DIR))
        found, found_sites, found_unresolved = _scan_operational_source(
            label, path.read_text(encoding="utf-8-sig")
        )
        rebound |= found
        for name, locations in found_sites.items():
            sites.setdefault(name, []).extend(locations)
        unresolved.extend(found_unresolved)
    return rebound, sites, unresolved


def _scan_facade_seam() -> tuple[set[str], dict, list, list]:
    test_names, test_sites, test_unresolved = _scan_test_corpus()
    operational_names, operational_sites, operational_unresolved = _scan_operational_modules()
    sites = {name: list(locations) for name, locations in test_sites.items()}
    for name, locations in operational_sites.items():
        sites.setdefault(name, []).extend(locations)
    return test_names | operational_names, sites, test_unresolved, operational_unresolved


# B: places unreachable through a facade patch.

def _default_value_name_positions(tree: ast.AST) -> set[tuple[int, int]]:
    """(lineno, col_offset) of every `Name` node inside a function's default-value
    expressions (`args.defaults` / `args.kw_defaults`).

    A default-value expression is evaluated exactly once, at `def` time (module import
    time) -- long before any test gets a chance to monkeypatch anything. A name read
    only from such a position can never be reached by a facade patch regardless of
    whether the surrounding module binds it early or late, so §2.3/§3.4.2 requires
    excluding it rather than reporting an unfixable permanent red.
    """
    positions: set[tuple[int, int]] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in list(node.args.defaults) + list(node.args.kw_defaults):
                if default is None:
                    continue
                for sub in ast.walk(default):
                    if isinstance(sub, ast.Name):
                        positions.add((sub.lineno, sub.col_offset))
    return positions


def _scan_git_module_source(label: str, source: str) -> tuple[dict, dict, dict]:
    """B-1/B-2 raw material for one `git/*.py` module's source text.

    Returns (import_bound, defined, usage_sites):
      * import_bound -- name -> import statement lineno, for every name a top-level
        `Import`/`ImportFrom` binds (B-1 candidates). Function-local (lazy) imports are
        not top-level nodes and are correctly invisible here.
      * defined -- name -> lineno, for every name a top-level `def`/`class`/assignment
        defines in this module (B-2 candidates).
      * usage_sites -- name -> [(label, lineno), ...], every place in the WHOLE module
        (any nesting depth) that reads the name as a bare `Name` in `Load` context,
        excluding default-value positions. Used both as the B-2 membership test (a
        `defined` name only counts if it has at least one usage site) and as the
        informational "call site" list for B-1 failure messages.
    """
    tree = ast.parse(source, filename=label)

    import_bound: dict = {}
    defined: dict = {}

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                import_bound[bound] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                bound = alias.asname or alias.name
                import_bound[bound] = node.lineno
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined[node.name] = node.lineno
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    defined[target.id] = node.lineno
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                defined[node.target.id] = node.lineno

    candidates = set(import_bound) | set(defined)
    excluded = _default_value_name_positions(tree)

    usage_sites: dict = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in candidates
            and (node.lineno, node.col_offset) not in excluded
        ):
            usage_sites.setdefault(node.id, []).append((label, node.lineno))

    return import_bound, defined, usage_sites


def _scan_git_modules() -> dict:
    """path -> (import_bound, defined, usage_sites) for every `git/*.py` module."""
    result: dict = {}
    for path in _GIT_MODULE_PATHS:
        label = str(path.relative_to(_SERVER_DIR))
        source = path.read_text(encoding="utf-8")
        result[label] = _scan_git_module_source(label, source)
    return result


def _b1_violations(patched: set[str], sites: dict, git_modules: dict) -> list[dict]:
    violations = []
    for module_label, (import_bound, _defined, usage_sites) in sorted(
        git_modules.items()
    ):
        for name in sorted(set(import_bound) & patched):
            violations.append({
                "name": name,
                "module": module_label,
                "early_bound_at": (module_label, import_bound[name]),
                "bare_call_sites": usage_sites.get(name, []),
                "patched_at": sites.get(name, []),
            })
    return violations


def _b2_violations(patched: set[str], sites: dict, git_modules: dict) -> list[dict]:
    violations = []
    for module_label, (_import_bound, defined, usage_sites) in sorted(
        git_modules.items()
    ):
        for name in sorted(set(defined) & patched):
            call_sites = usage_sites.get(name, [])
            if not call_sites:
                continue
            violations.append({
                "name": name,
                "module": module_label,
                "defined_at": (module_label, defined[name]),
                "bare_call_sites": call_sites,
                "patched_at": sites.get(name, []),
            })
    return violations


def _format_locations(locations) -> str:
    return ", ".join(f"{loc[0]}:{loc[1]}" for loc in locations) or "(none)"


# Tests.

def test_no_facade_patch_target_is_early_bound_in_a_git_module():
    patched, sites, _test_unresolved, _operational_unresolved = _scan_facade_seam()
    git_modules = _scan_git_modules()
    violations = _b1_violations(patched, sites, git_modules)

    lines = []
    for v in violations:
        lines.append(
            f"  - `{v['name']}`: early-bound import at "
            f"{_format_locations([v['early_bound_at']])}, "
            f"read bare at {_format_locations(v['bare_call_sites'])}, "
            f"patched by test(s) at {_format_locations(v['patched_at'])} "
            f"-- fix: remove the top-level import and call `_gs.{v['name']}(...)` "
            f"(lazy `from flowgate.delivery.gate.merge import review as _gs`) "
            f"instead of the bare name."
        )
    assert not violations, (
        f"{len(violations)} facade-patched name(s) are shadowed by an early-bound "
        f"import in a git/ module (NR0025 권고2):\n" + "\n".join(lines)
    )


def test_no_facade_patch_target_is_reached_bare_inside_its_module():
    patched, sites, _test_unresolved, _operational_unresolved = _scan_facade_seam()
    git_modules = _scan_git_modules()
    violations = _b2_violations(patched, sites, git_modules)

    lines = []
    for v in violations:
        lines.append(
            f"  - `{v['name']}`: defined at {_format_locations([v['defined_at']])}, "
            f"called bare at {_format_locations(v['bare_call_sites'])}, "
            f"patched by test(s) at {_format_locations(v['patched_at'])} "
            f"-- fix: call `_gs.{v['name']}(...)` "
            f"(lazy `from flowgate.delivery.gate.merge import review as _gs`) "
            f"at every call site listed above, instead of the bare name."
        )
    assert not violations, (
        f"{len(violations)} facade-patched name(s) are called by bare name inside "
        f"the very module that defines them (NR0025 권고2/§9):\n" + "\n".join(lines)
    )


def test_the_seam_scan_itself_is_not_vacuous():
    # 1. The module glob found a believable slice of the real package.
    git_modules = _scan_git_modules()
    assert len(git_modules) >= 12, (
        f"expected >=12 git/*.py modules, found {len(git_modules)}: "
        f"{sorted(git_modules)} -- the glob itself may be broken"
    )
    module_stems = {Path(label).stem for label in git_modules}
    for expected in ("credentials", "refs", "conflict", "cleanup"):
        assert expected in module_stems, (
            f"expected git/{expected}.py among scanned modules, got {sorted(module_stems)}"
        )

    # 2. The A-side (test corpus) scan found a believable inventory, not an empty set
    #    from a broken alias/AST walk.
    # re-measured to 375. It read 366 ('s measurement) and had
    # already drifted to 374 before this group touched anything — eight files added by
    # other merged groups that did not re-measure, which is why this assertion was
    # already failing on the branch base. the earlier implementation adds
    # tests/test_final_approval_conflict_intent_0555.py, the ninth.
    # re-measured after adding test_git_branches_0594.py. Measured with
    # `len(tuple(sorted(_TESTS_DIR.glob("**/*.py"))))`, not estimated.
    # re-measured after adding test_git_merge_target_0594.py (380 -> 381);
    # the patched-name counts below were re-measured too and did not move.
    test_paths = tuple(sorted(_TESTS_DIR.glob("**/*.py")))
    # merge 104 (main + 0594): re-measured on the merged tree — 391.
    assert len(test_paths) == 391, (
        f"expected 391 test files, found {len(test_paths)}"
    )
    test_patched, _test_sites, test_unresolved = _scan_test_corpus()
    operational, operational_sites, operational_unresolved = _scan_operational_modules()
    patched = test_patched | operational
    # 71 -> 72 / 73 -> 75. Re-measured, not adjusted by the delta: the
    # test-patched count was exact on the branch base, but the combined count had
    # already drifted to 74 there (an operational rebinding another merged group added
    # without re-measuring), which is the second reason this assertion was already
    # failing before the earlier implementation. The one name the earlier implementation adds is `_emit`, which
    # tests/test_final_approval_conflict_intent_0555.py patches to observe WHEN the
    # git completion event is published relative to the deferred approval commit
    #. `_emit` is defined in git_service.py itself, not in a git/*
    # module, so `test_no_facade_patch_target_is_reached_bare_inside_its_module` has
    # nothing to say about it -- this is an inventory count, not a new seam.
    # merge 104 (main + 0594): re-measured on the merged tree, 76 / 79 -- the exact
    # union of both sides (main measured 75 / 78, 0594 measured 72 / 74); the one name
    # adds over main is `get_storage_root` (tests/test_git_branches_0594.py).
    assert len(test_patched) == 76, (
        f"expected 76 test facade-patched names, found {len(test_patched)}"
    )
    assert len(patched) == 79, (
        f"expected 79 combined facade seam names, found {len(patched)}: {sorted(patched)}"
    )
    for expected in ("finalize", "get_finalize_state", "precheck_approve_git_action"):
        assert expected in operational, (
            f"expected operational rebinding of {expected}, got {sorted(operational)}"
        )
        assert operational_sites.get(expected), f"missing provenance for {expected}"
    assert len(patched) >= 60, (
        f"expected >=60 facade-patched names, found {len(patched)}: {sorted(patched)} "
        "-- the test-corpus scan itself may be broken"
    )
    for expected in ("_run_git", "_project_name", "src_root", "db_git"):
        assert expected in patched, (
            f"expected `{expected}` among facade-patched names, got a scan of "
            f"{len(patched)} names that does not include it -- the scan may be broken"
        )

    # 3. No dynamic patch this scanner cannot resolve to a literal name (§3.4.1's
    #    "unresolvable dynamic patch" list). The baseline for this corpus is 0; a nonzero
    #    count means some test patches a `git_service` alias with a computed attribute
    #    name that this scanner -- and therefore §3.4's whole guarantee -- cannot see.
    assert test_unresolved == [], (
        f"{len(test_unresolved)} dynamic (non-literal-name) facade patch(es) found -- "
        f"this scanner cannot verify these are reachable: {test_unresolved!r}"
    )
    assert operational_unresolved == [], (
        f"{len(operational_unresolved)} dynamic operational facade rebinding(s) found "
        f"-- this scanner cannot verify these are reachable: {operational_unresolved!r}"
    )

    # 4. Mutation proof: feed synthetic sources through the same scanner functions the
    #    real tests use, and confirm each failure mode is actually detected. Without
    #    this, all the assertions above could pass merely because the scanner finds
    #    nothing everywhere (a scanner that always returns empty sets would make both
    #    seam tests vacuously green).
    fake_test_source = (
        "from flowgate.delivery.gate.merge import review as svc\n"
        "\n"
        "def test_x(monkeypatch):\n"
        "    monkeypatch.setattr(svc, \"_mutation_probe_name\", lambda: None)\n"
    )
    fake_patched, fake_sites, _ = _scan_test_source("<synthetic-test>", fake_test_source)
    assert "_mutation_probe_name" in fake_patched, (
        "synthetic patch on a git_service alias was not detected by "
        "_scan_test_source -- the A-side scanner is not actually scanning"
    )
    assert fake_sites["_mutation_probe_name"] == [("<synthetic-test>", 4)]

    fake_operational_source = (
        "from flowgate.delivery.gate.merge import review as svc\n"
        "\n"
        "def install(value):\n"
        "    svc._mutation_probe_name = value\n"
        "    setattr(svc, \"_mutation_probe_setattr\", value)\n"
    )
    fake_operational, fake_operational_sites, fake_operational_unresolved = (
        _scan_operational_source("<synthetic-operational>", fake_operational_source)
    )
    assert fake_operational == {
        "_mutation_probe_name", "_mutation_probe_setattr"
    }, "synthetic operational rebindings were not detected"
    assert fake_operational_sites["_mutation_probe_name"] == [
        ("<synthetic-operational>", 4)
    ]
    assert fake_operational_unresolved == []

    fake_module_source_b1 = (
        "from .credentials import _mutation_probe_name\n"
        "\n"
        "def use_it():\n"
        "    return _mutation_probe_name()\n"
    )
    fake_import_bound, _fake_defined, fake_usage = _scan_git_module_source(
        "<synthetic-module-b1>", fake_module_source_b1
    )
    assert fake_import_bound.get("_mutation_probe_name") == 1, (
        "synthetic top-level import was not detected by _scan_git_module_source -- "
        "the B-1 scanner is not actually scanning"
    )
    assert fake_usage.get("_mutation_probe_name") == [("<synthetic-module-b1>", 4)]

    fake_module_source_b2 = (
        "def _mutation_probe_name():\n"
        "    return 1\n"
        "\n"
        "def use_it():\n"
        "    return _mutation_probe_name()\n"
    )
    _fake_import_bound2, fake_defined2, fake_usage2 = _scan_git_module_source(
        "<synthetic-module-b2>", fake_module_source_b2
    )
    assert fake_defined2.get("_mutation_probe_name") == 1, (
        "synthetic top-level def was not detected by _scan_git_module_source -- "
        "the B-2 scanner is not actually scanning"
    )
    assert fake_usage2.get("_mutation_probe_name") == [("<synthetic-module-b2>", 5)]

    # §3.8 ② -- the def-time-default exclusion is load-bearing: without it a name used
    # only inside a default-value expression would be an unfixable permanent red.
    fake_module_source_default = (
        "_WAIT = 5\n"
        "\n"
        "def _acquire(wait=_WAIT):\n"
        "    return wait\n"
    )
    _fake_import_bound3, fake_defined3, fake_usage3 = _scan_git_module_source(
        "<synthetic-module-default>", fake_module_source_default
    )
    assert fake_defined3.get("_WAIT") == 1
    assert fake_usage3.get("_WAIT", []) == [], (
        "a Name read only inside a function's default-value expression must be "
        "excluded from B-2 usage sites (def-time evaluation, §2.3/§3.4.2) -- got "
        f"{fake_usage3.get('_WAIT')!r}"
    )
