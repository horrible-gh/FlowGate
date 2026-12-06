"""Korean comments and internal work references in server Python sources that the baselines do not cover.

``tools/korean_comment_baseline.py`` and ``tools/internal_comment_baseline.py`` keep a baseline of such
comments (``baseline/*.txt``) and refuse new rows. Their ``--check`` needs the JavaScript parser of ``client_gui``;
this file runs the same scan on the Python sources of ``server/`` from the shared ``sources`` (no parser, no node).
The rows the baselines miss today are listed in ``allowlist/structure/`` and only shrink.
"""
import importlib.util
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
TOOLS = REPO / "tools"
TOOL_NAMES = ("korean_comment_baseline", "internal_comment_baseline")
DIGEST = re.compile(r"[a-f0-9]{64}")


@pytest.fixture(scope="module")
def tools():
    """Both tools as modules, loaded from their paths (the second imports the first by name)."""
    loaded = {}
    for name in TOOL_NAMES:
        spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
        loaded[name] = sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded[name])
    yield loaded
    for name in TOOL_NAMES:
        sys.modules.pop(name, None)


def tool_sources(sources, pattern) -> dict[str, str]:
    """``{"server/<path>": text}`` of the Python files whose text matches ``pattern``."""
    return {f"server/{path}": text for path, text in sources.text.items() if pattern.search(text)}


def rows_outside(tool, korean, baseline: Counter, texts: dict[str, str]) -> dict[str, int]:
    """``{"<path><TAB><digest>": count}`` of the comment rows of ``texts`` that ``baseline`` does not hold."""
    wanted = {path for path in texts if not tool.excluded(path)}
    found = korean.counts(tool.scan_sources({path: texts[path] for path in wanted}))
    return {f"{path}\t{digest}": count for (path, digest), count in (found - baseline).items()}


def read_baseline(korean, name: str) -> Counter:
    return korean.load_baseline((REPO / name).read_text(encoding="utf-8"))


def test_korean_comments_outside_the_baseline_are_exactly_the_allowlist(tools, sources, ratchet):
    korean = tools["korean_comment_baseline"]
    texts = tool_sources(sources, korean.HANGUL)

    found = rows_outside(korean, korean, read_baseline(korean, korean.BASELINE), texts)

    ratchet.check("korean_comment_rows", found)


def test_internal_references_outside_the_baseline_are_exactly_the_allowlist(tools, sources, ratchet):
    korean, internal = tools["korean_comment_baseline"], tools["internal_comment_baseline"]
    texts = tool_sources(sources, internal.INTERNAL_ID)

    found = rows_outside(internal, korean, read_baseline(korean, internal.BASELINE), texts)

    ratchet.check("internal_comment_rows", found)


@pytest.mark.parametrize("name", ["korean_comment_rows", "internal_comment_rows"])
def test_allowlist_rows_have_the_baseline_row_form(ratchet, name):
    listed, errors = ratchet.listed(name)

    assert errors == []
    assert [key for key in listed if not DIGEST.fullmatch(key.rpartition("\t")[2])] == []


def test_comment_with_hangul_outside_the_baseline_is_found(tools):
    korean = tools["korean_comment_baseline"]
    text = "x = 1  # " + chr(0xD55C) + chr(0xAE00) + " " + chr(0xC8FC) + "\n"

    found = rows_outside(korean, korean, Counter(), {"server/flowgate/a.py": text})

    assert list(found.values()) == [1]
    assert next(iter(found)).startswith("server/flowgate/a.py\t")


def test_comment_row_already_in_the_baseline_is_not_found(tools):
    korean = tools["korean_comment_baseline"]
    text = "x = 1  # " + chr(0xD55C) + chr(0xAE00) + "\n"
    row = korean.counts(korean.scan_sources({"server/flowgate/a.py": text}))

    assert rows_outside(korean, korean, row, {"server/flowgate/a.py": text}) == {}


def test_internal_work_reference_in_a_comment_is_found_but_not_in_a_string(tools):
    korean, internal = tools["korean_comment_baseline"], tools["internal_comment_baseline"]
    text = "x = 'T0123'  # see T0456\n"

    found = rows_outside(internal, korean, Counter(), {"server/flowgate/a.py": text})

    assert list(found.values()) == [1]


def test_files_the_tools_exclude_are_not_scanned(tools):
    internal = tools["internal_comment_baseline"]
    text = "# see T0456\n"

    assert rows_outside(internal, tools["korean_comment_baseline"], Counter(),
                        {"server/sql/migrations/a.py": text}) == {}
