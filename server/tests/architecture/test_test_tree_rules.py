"""Rules of the test tree: checked on the real tree and shown on small made-up trees."""
from pathlib import Path

import pytest

from testkit import rules

TESTS = Path(__file__).resolve().parents[1]
SERVER = TESTS.parent
SERVER_IMPORT = "from flowgate.infra.db import connection\n"
# Written in two pieces so that this file holds no such statement itself.
ROW_WRITE = "IN" + "SERT INTO users (user_id) VALUES (1)"


def make_tree(root: Path, files: dict) -> Path:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


def rules_hit(problems: list) -> set:
    return {problem.split(": ")[1] for problem in problems}


def test_test_tree_follows_the_rules():
    problems = rules.check_tree(TESTS, rules.structure_roots(SERVER))

    if problems:
        pytest.fail("test tree rule violations:\n" + "\n".join(problems), pytrace=False)


def test_test_tree_has_no_top_folder_outside_the_structure_roots():
    problems = rules.check_top_folders(TESTS, rules.structure_roots(SERVER))

    if problems:
        pytest.fail("test tree top folders:\n" + "\n".join(problems), pytrace=False)


def test_structure_roots_are_the_server_top_packages_and_the_extra_folders():
    roots = rules.structure_roots(SERVER)

    assert {"architecture", "boot", "e2e", "migrations", "flow", "shared"} <= set(roots)
    assert "testkit" not in roots


def test_clean_test_file_has_no_violation(tmp_path):
    source = (SERVER_IMPORT + "from testkit import seed\n\n\n"
              "def test_store_is_bound(store):\n    assert connection.get_store() is store\n")
    root = make_tree(tmp_path, {"flow/graph/test_draft_save.py": source})

    assert rules.check_tree(root) == []


VIOLATIONS = {
    "import of another test file": (
        "flow/graph/test_a.py", "from flow.graph.test_b import helper\n", "test-import"),
    "import of a conftest": (
        "flow/graph/test_a.py", "import conftest\n", "test-import"),
    "relative import": (
        "flow/graph/test_a.py", "from . import helpers\n", "test-import"),
    "monkeypatch.setattr": (
        "flow/graph/test_a.py",
        SERVER_IMPORT + "\n\ndef test_a(monkeypatch):\n    monkeypatch.setattr(connection, 'STORE', None)\n",
        "attribute-swap"),
    "assignment to a server module attribute": (
        "flow/graph/test_a.py", SERVER_IMPORT + "\n\ndef test_a():\n    connection.STORE = None\n",
        "attribute-swap"),
    "mock import": (
        "flow/graph/test_a.py", "from unittest import mock\n", "attribute-swap"),
    "attribute swap in a conftest": (
        "flow/graph/conftest.py", SERVER_IMPORT + "connection.STORE = None\n", "attribute-swap"),
    "sleep": (
        "flow/graph/test_a.py", "import time\n\n\ndef test_a():\n    time.sleep(1)\n", "forbidden-call"),
    "imported sleep": (
        "flow/graph/test_a.py", "from time import sleep\n", "forbidden-call"),
    "sleep through a module alias": (
        "flow/graph/test_a.py", "import time as t\n\n\ndef test_a():\n    t.sleep(1)\n", "forbidden-call"),
    "sleep through a function alias": (
        "flow/graph/test_a.py", "from time import sleep as nap\n\n\ndef test_a():\n    nap(1)\n", "forbidden-call"),
    "sleep passed on as a value": (
        "flow/graph/test_a.py", "import time as t\n\n\ndef test_a():\n    pause = t.sleep\n    pause(1)\n",
        "forbidden-call"),
    "direct database connection": (
        "flow/graph/test_a.py", "import sqlite3\n\n\ndef test_a():\n    sqlite3.connect(':memory:')\n",
        "forbidden-call"),
    "database connection through a module alias": (
        "flow/graph/test_a.py", "import sqlite3 as db\n\n\ndef test_a():\n    db.connect(':memory:')\n",
        "forbidden-call"),
    "database connection through a function alias": (
        "flow/graph/test_a.py",
        "from sqlite3 import connect as open_db\n\n\ndef test_a():\n    open_db(':memory:')\n", "forbidden-call"),
    "row written with SQL": (
        "flow/graph/test_a.py", f"def test_a(store):\n    store.execute('{ROW_WRITE}')\n", "forbidden-call"),
    "tier marker": (
        "flow/graph/test_a.py", "import pytest\n\n\n@pytest.mark.slow\ndef test_a():\n    pass\n", "marker"),
    "area marker": (
        "flow/graph/test_a.py", "import pytest\n\npytestmark = pytest.mark.area('flow.graph')\n", "marker"),
    "number in the file name": (
        "flow/graph/test_run_2.py", "def test_a():\n    pass\n", "name"),
    "part counter in the file name": (
        "flow/graph/test_run_part2.py", "def test_a():\n    pass\n", "name"),
    "part suffix without a counter": (
        "flow/graph/test_example_part.py", "def test_a():\n    pass\n", "name"),
    "part marker inside the file name": (
        "flow/graph/test_multi_part_upload.py", "def test_a():\n    pass\n", "name"),
    "part marker in a folder name": (
        "flow/graph/run_part/test_stop.py", "def test_a():\n    pass\n", "name"),
    "card number in the file name": (
        "flow/graph/test_f144_stop.py", "def test_a():\n    pass\n", "name"),
    "number in a folder name": (
        "flow/graph/run_0132/test_stop.py", "def test_a():\n    pass\n", "name"),
    "more than 400 lines": (
        "flow/graph/test_a.py", "def test_a():\n    pass\n" + "# filler\n" * 400, "size"),
    "more than 30 tests": (
        "flow/graph/test_a.py", "".join(f"def test_{chr(97 + i // 26)}{chr(97 + i % 26)}():\n    pass\n\n\n"
                                        for i in range(31)), "size"),
    "package marker file": (
        "flow/graph/__init__.py", "", "package"),
    "file that does not parse": (
        "flow/graph/test_a.py", "def test_a(:\n", "syntax"),
}


@pytest.mark.parametrize("case", sorted(VIOLATIONS))
def test_violation_is_reported_under_its_rule(tmp_path, case):
    name, source, rule = VIOLATIONS[case]
    root = make_tree(tmp_path, {name: source})

    problems = rules.check_tree(root)

    assert rules_hit(problems) == {rule}
    assert all(problem.startswith(f"{name}: ") for problem in problems)


@pytest.mark.parametrize("name", ["test_participants.py", "test_partial_update.py", "test_utf8_names.py",
                                  "test_two_step_login.py"])
def test_words_that_are_not_counters_are_allowed_in_names(tmp_path, name):
    root = make_tree(tmp_path, {f"flow/graph/{name}": "def test_a():\n    pass\n"})

    assert rules.check_tree(root) == []


def test_other_functions_of_a_watched_module_are_allowed(tmp_path):
    source = ("import time as t\nfrom sqlite3 import IntegrityError\n\n\n"
              "def test_a():\n    assert t.monotonic() > 0 and IntegrityError is not None\n")
    root = make_tree(tmp_path, {"flow/graph/test_a.py": source})

    assert rules.check_tree(root) == []


def test_file_at_the_limits_is_allowed(tmp_path):
    tests = "".join(f"def test_{chr(97 + i // 26)}{chr(97 + i % 26)}():\n    pass\n" for i in range(30))
    source = tests + "# filler\n" * (rules.MAX_LINES - 60)
    root = make_tree(tmp_path, {"flow/graph/test_a.py": source})

    assert len(source.splitlines()) == rules.MAX_LINES
    assert rules.check_tree(root) == []


def test_split_folder_next_to_its_original_file_is_reported(tmp_path):
    body = "def test_a():\n    pass\n"
    root = make_tree(tmp_path, {"flow/graph/test_run_stop.py": body, "flow/graph/run_stop/test_drain.py": body})

    assert rules.check_tree(root) == [
        "flow/graph/test_run_stop.py: split-leftover: run_stop/ exists next to the file"]


def test_split_folder_alone_is_allowed(tmp_path):
    root = make_tree(tmp_path, {"flow/graph/run_stop/test_drain.py": "def test_a():\n    pass\n"})

    assert rules.check_tree(root) == []


def test_testkit_is_exempt_from_the_test_file_rules(tmp_path):
    source = SERVER_IMPORT + "\n\ndef bind(monkeypatch):\n    monkeypatch.setattr(connection, 'STORE', None)\n"
    root = make_tree(tmp_path, {"testkit/fakes/test_like_name.py": source, "testkit/__init__.py": ""})

    assert rules.check_tree(root) == []


def test_only_the_named_roots_are_checked(tmp_path):
    bad = "import time\n\n\ndef test_a():\n    time.sleep(1)\n"
    root = make_tree(tmp_path, {"flow/graph/test_a.py": bad, "elsewhere/test_b.py": bad})

    problems = rules.check_tree(root, ["flow"])

    assert [problem.split(": ")[0] for problem in problems] == ["flow/graph/test_a.py"]


# ── top-level folders ───────────────────────────────────────────────────────

ALLOWED_TREE = {"flow/graph/test_draft_save.py": "def test_a():\n    pass\n", "testkit/__init__.py": "",
                "conftest.py": "", "__pycache__/conftest.cpython-313.pyc": "",
                ".pytest_cache/README.md": ""}


@pytest.mark.parametrize("folder", ["modules", "regression", "app", "integration"])
def test_top_folder_outside_the_structure_roots_is_reported(tmp_path, folder):
    root = make_tree(tmp_path, {**ALLOWED_TREE, f"{folder}/flow_gate/test_remote_api.py": "def test_a():\n    pass\n"})

    problems = rules.check_top_folders(root, ["flow"])

    assert rules_hit(problems) == {"top-folder"}
    assert [problem.split(": ")[0] for problem in problems] == [folder]


def test_empty_leftover_top_folder_is_reported_too(tmp_path):
    root = make_tree(tmp_path, ALLOWED_TREE)
    (root / "modules" / "flow_gate" / "__pycache__").mkdir(parents=True)

    assert [problem.split(": ")[0] for problem in rules.check_top_folders(root, ["flow"])] == ["modules"]


def test_tree_with_only_structure_roots_testkit_caches_and_hidden_folders_passes(tmp_path):
    root = make_tree(tmp_path, ALLOWED_TREE)

    assert rules.check_top_folders(root, ["flow"]) == []
