"""Temp files of the server's own code: a ``tempfile`` call without ``dir`` lands in the host's temp folder.

``ALLOWED`` lists the calls that exist today, by file. A call it does not cover fails, and so does an entry the code
no longer has: a new place passes ``dir``, and a run takes its folder from ``delivery/gate/run_folders.py``.
"""
import ast
from collections import Counter

import pytest

# {function: how many positional arguments a call has when the last of them is ``dir``}
DIR_ARGUMENT = {"mkdtemp": 3, "mkstemp": 3, "TemporaryDirectory": 3, "NamedTemporaryFile": 7, "TemporaryFile": 7,
                "SpooledTemporaryFile": 8}
ALLOWED = {
    "flowgate/ai/invoke/run_source_ledger.py": 2,
    "flowgate/ai/providers/provider_probe.py": 1,
    "flowgate/delivery/gate/merge/conflict.py": 2,
    "flowgate/delivery/gate/merge/finalize/recovery.py": 1,
    "flowgate/delivery/report/commit/commit.py": 1,
    "flowgate/delivery/report/reflection/service.py": 1,
    "flowgate/flow/graph/run/execution/workspace.py": 1,
    "flowgate/infra/git/command.py": 1,
    "flowgate/infra/git/status.py": 1,
    "flowgate/interaction/chat/runtime/run_changes.py": 1,
    "flowgate/interaction/chat/session/run_changes.py": 1,
    "flowgate/workspace/conversation/media/audio.py": 1,
    "flowgate/workspace/document/attachments/flow.py": 1,
    "flowgate/workspace/project/tree/routes.py": 1,
    "flowgate/workspace/voice/service.py": 3,
    "flowgate/workspace/voice/sherpa_runtime.py": 1,
}


def calls_without_dir(tree: ast.AST) -> list[int]:
    """Line numbers of the ``tempfile`` calls of ``tree`` that name no ``dir`` (import aliases are followed)."""
    modules, functions = set(), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.asname or alias.name for alias in node.names if alias.name == "tempfile"}
        elif isinstance(node, ast.ImportFrom) and node.module == "tempfile" and not node.level:
            functions |= {alias.asname or alias.name: alias.name for alias in node.names if alias.name in DIR_ARGUMENT}
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = node.func
        if isinstance(called, ast.Attribute) and isinstance(called.value, ast.Name) and called.value.id in modules:
            name = called.attr
        elif isinstance(called, ast.Name):
            name = functions.get(called.id)
        else:
            continue
        if name not in DIR_ARGUMENT:
            continue
        given = {keyword.arg: keyword.value for keyword in node.keywords}
        value = given.get("dir") or (node.args[DIR_ARGUMENT[name] - 1] if len(node.args) >= DIR_ARGUMENT[name] else None)
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            lines.append(node.lineno)
    return sorted(lines)


def differences(found: dict, allowed: dict) -> list[str]:
    """``+`` a file with more calls than listed, ``-`` a listed entry the code no longer has (or has fewer of)."""
    extra, gone = Counter(found) - Counter(allowed), Counter(allowed) - Counter(found)
    return [f"+ {path}\t{extra[path]}" for path in sorted(extra)] + [f"- {path}\t{gone[path]}" for path in sorted(gone)]


def test_temp_calls_without_a_folder_are_exactly_the_listed_ones(sources):
    found = {}
    for path in sources.paths("flowgate/"):
        if "tempfile" in sources.text[path]:
            lines = calls_without_dir(sources.tree(path))
            if lines:
                found[path] = len(lines)

    problems = differences(found, ALLOWED)

    if problems:
        pytest.fail("tempfile calls without dir (+ new, - listed but gone):\n" + "\n".join(problems), pytrace=False)


@pytest.mark.parametrize("source, lines", [
    ("import tempfile\ntempfile.mkdtemp(prefix='x')\n", [2]),
    ("import tempfile as t\nt.TemporaryDirectory()\n", [2]),
    ("from tempfile import mkstemp as made\nmade()\n", [2]),
    ("import tempfile\ntempfile.NamedTemporaryFile(dir=None)\n", [2]),
    ("import tempfile\ntempfile.mkdtemp('a', 'b')\ntempfile.SpooledTemporaryFile(10)\n", [2, 3]),
    ("import tempfile\ntempfile.mkdtemp(dir=folder)\ntempfile.mkstemp('a', 'b', folder)\n", []),
    ("import tempfile\ntempfile.gettempdir()\n", []),
    ("def mkdtemp():\n    pass\n\n\nmkdtemp()\n", []),
])
def test_a_call_is_found_unless_it_names_a_folder(source, lines):
    assert calls_without_dir(ast.parse(source)) == lines


def test_a_new_call_and_a_listed_call_that_is_gone_are_both_reported():
    assert differences({"a.py": 2, "b.py": 1}, {"a.py": 1, "b.py": 1}) == ["+ a.py\t1"]
    assert differences({"a.py": 1}, {"a.py": 2, "b.py": 1}) == ["- a.py\t1", "- b.py\t1"]
