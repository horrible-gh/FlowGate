"""Every server test has one owner; stale map patterns must be removed."""
from pathlib import Path

import pytest
from area_selection import AreaMap

pytestmark = pytest.mark.fast


def test_server_test_area_coverage_and_patterns():
    mapping = AreaMap(Path(__file__).resolve().parents[2])
    mapping.validate_patterns()
    assert set(mapping.owners) == set(mapping.files)


def test_client_test_area_coverage_and_patterns():
    import json
    from fnmatch import fnmatchcase

    root = Path(__file__).resolve().parents[3] / "client_gui"
    areas = json.loads((root / "tests/areas.json").read_text(encoding="utf-8"))["area"]
    files = {path.relative_to(root).as_posix() for path in (root / "tests").rglob("*.spec.ts")}
    owners = {path: set() for path in files}
    for name, config in areas.items():
        assert config["tests"], name
        for pattern in config["tests"]:
            assert not any(char in pattern for char in "[]{}\\"), pattern
            matched = {path for path in files if fnmatchcase(path, pattern)}
            assert matched, f"Empty client test pattern: {name}: {pattern}"
            for path in matched:
                owners[path].add(name)
    invalid = {path: sorted(names) for path, names in owners.items() if len(names) != 1}
    assert files and not invalid, invalid




# These suites were split without changing their source dependencies. Keep the
# expected families explicit so a new unrelated source match still fails.
GIT_TARGET = {f"git.target_{name}.{part}" for name, count in
              (("core", 3), ("recovery", 2), ("candidates", 3))
              for part in range(1, count + 1)}
GIT_INTEGRATION = {"git.integration_contracts"} | {
    f"git.integration_{name}.{part}" for name, count in
    (("conflicts", 5), ("review", 4), ("worktrees", 3))
    for part in range(1, count + 1)}
GRAPH_PERSISTENCE = {f"graph.integration_persistence_{part}" for part in range(1, 10)}


@pytest.mark.parametrize("changed, expected", [
    # A file owned by one sub-area: that sub-area plus the package catch-all, nothing else.
    ("flowgate/delivery/gate/merge/branches/merge.py", {"git.core", "git.merge"} | GIT_TARGET | GIT_INTEGRATION),
    ("flowgate/infra/git/worktree/service.py", {"git.core", "git.worktree"} | GIT_INTEGRATION),
    ("flowgate/flow/graph/engine/run/service.py", {"graph.definition", "graph.run"} | GRAPH_PERSISTENCE),
    # A shared part: every sibling whose source imports it runs too (0053, review of seq 99).
    ("flowgate/infra/git/command.py", {"git.core", "git.merge", "git.recovery", "git.worktree"} | GIT_TARGET | GIT_INTEGRATION),
    ("flowgate/infra/git/locks/manager.py", {"git.core", "git.merge", "git.recovery", "git.worktree", "git.remote"} | GIT_TARGET | GIT_INTEGRATION),
    ("flowgate/flow/graph/model/graph_model.py", {"graph.definition", "graph.run", "graph.attempt"} | GRAPH_PERSISTENCE),
    ("flowgate/flow/graph/canvas/flow_guard.py",
     {"graph.definition", "graph.run", "graph.attempt", "graph.root", "graph.workflow"} | GRAPH_PERSISTENCE),
    # Imported by no sibling: stays inside the catch-all sub-area.
    ("flowgate/infra/git/status.py", {"git.core"} | GIT_INTEGRATION),
    ("flowgate/flow/graph/http/canvas_routes.py", {"graph.definition"}),
])
def test_shared_package_parts_select_the_sub_areas_that_import_them(changed, expected):
    """git.core / graph.definition take the whole package glob. If a shared part selected only
    them, changing command.py would skip the merge/worktree/recovery tests that run through it;
    if `also` tied the siblings together, every git source would run all of git again."""
    mapping = AreaMap(Path(__file__).resolve().parents[2])
    for tier in ("veryfast", "standard"):
        assert mapping.select(None, changed, tier) == expected
