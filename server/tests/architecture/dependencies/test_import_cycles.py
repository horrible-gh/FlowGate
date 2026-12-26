"""Import-time cycles between server modules: the ones that exist are listed and only shrink."""
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[3]


def cyclic_modules(graph: dict) -> dict[str, int]:
    """``{module: size of its cycle}`` for every module that lies on an import-time cycle.

    The cycles are the strongly connected components with more than one module (Tarjan, iterative).
    """
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    found: dict[str, int] = {}
    counter = 0
    for root in sorted(graph):
        if root in index:
            continue
        work = [(root, iter(sorted(graph[root])))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in graph:
                    continue
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(sorted(graph[child]))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                members = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    members.append(member)
                    if member == node:
                        break
                if len(members) > 1:
                    found.update({member: len(members) for member in members})
    return found


def test_import_time_cycles_are_exactly_the_allowlist(imports, ratchet):
    ratchet.check("import_cycles", cyclic_modules(imports.module_graph()))


@pytest.mark.parametrize("statement", [
    "from flowgate.infra.git.base import group_work",
    "from flowgate.delivery.gate.merge import review",
    "from flowgate.delivery.report.tr2 import file_policy",
])
def test_module_can_be_the_first_one_a_process_imports(statement):
    done = subprocess.run([sys.executable, "-c", statement], cwd=SERVER, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=50)

    assert done.returncode == 0, done.stderr


@pytest.fixture
def cycles_of(tmp_path, imports, sources):
    """``cycles_of({path: text})``: the cyclic modules of a small made-up server tree."""
    def run(files: dict) -> dict[str, int]:
        for name, text in files.items():
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return cyclic_modules(type(imports)(type(sources)(tmp_path)).module_graph())

    return run


def test_graph_without_a_cycle_is_empty():
    assert cyclic_modules({"a": {"b"}, "b": {"c"}, "c": set()}) == {}


def test_two_modules_importing_each_other_form_a_cycle():
    assert cyclic_modules({"a": {"b"}, "b": {"a"}, "c": {"a"}}) == {"a": 2, "b": 2}


def test_separate_cycles_are_reported_with_their_own_size():
    graph = {"a": {"b"}, "b": {"c"}, "c": {"a"}, "x": {"y"}, "y": {"x"}, "z": {"x"}}

    assert cyclic_modules(graph) == {"a": 3, "b": 3, "c": 3, "x": 2, "y": 2}


def test_modules_importing_each_other_at_module_level_are_cyclic(cycles_of):
    files = {"flowgate/a/one.py": "from flowgate.a import two\n", "flowgate/a/two.py": "import flowgate.a.one\n"}

    assert cycles_of(files) == {"flowgate.a.one": 2, "flowgate.a.two": 2}


def test_import_inside_a_function_does_not_make_a_cycle(cycles_of):
    files = {"flowgate/a/one.py": "from flowgate.a import two\n",
             "flowgate/a/two.py": "def later():\n    import flowgate.a.one\n"}

    assert cycles_of(files) == {}


def test_import_under_type_checking_does_not_make_a_cycle(cycles_of):
    files = {"flowgate/a/one.py": "from flowgate.a import two\n",
             "flowgate/a/two.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import flowgate.a.one\n"}

    assert cycles_of(files) == {}


def test_relative_imports_are_resolved_against_the_package(cycles_of):
    files = {"flowgate/a/one.py": "from . import two\n", "flowgate/a/two.py": "from .one import value\n"}

    assert cycles_of(files) == {"flowgate.a.one": 2, "flowgate.a.two": 2}


def test_import_of_a_module_runs_the_init_of_the_packages_above_it(cycles_of):
    files = {
        "flowgate/x/__init__.py": "from flowgate.y import z\n",
        "flowgate/x/w.py": "",
        "flowgate/y/__init__.py": "",
        "flowgate/y/z.py": "import flowgate.x.w\n",
    }

    assert cycles_of(files) == {"flowgate.x": 2, "flowgate.y.z": 2}


def test_package_init_importing_its_own_module_is_not_a_cycle(cycles_of):
    files = {"flowgate/x/__init__.py": "from flowgate.x import w\n", "flowgate/x/w.py": "from flowgate.x import v\n",
             "flowgate/x/v.py": ""}

    assert cycles_of(files) == {}
