"""The comment baseline tools read baseline files that exist and match the sources they list.

The JavaScript sources need the parser of ``client_gui``; what is checked here is what the tools
read without it: where the baseline is, that no row of a Python, SQL or Markdown source is stale,
and that the test tree adds no row. Whether other sources add rows is the tools' own ``--check``.
"""
import importlib.util
import sys
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
TOOLS = REPO / "tools"
BASELINE_FOLDER = REPO / "server" / "tests" / "architecture" / "baseline"
TOOL_NAMES = ("korean_comment_baseline", "internal_comment_baseline")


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


def local_sources(korean, suffixes, wanted) -> dict:
    """``{path: text}`` of the scanned sources with one of ``suffixes`` whose text ``wanted`` matches."""
    sources = {}
    for path in korean.source_paths(REPO):
        relative = path.relative_to(REPO).as_posix()
        if path.suffix.lower() in suffixes:
            text = path.read_text(encoding="utf-8-sig")
            if wanted.search(text):
                sources[relative] = text
    return sources


def local_rows(baseline: Counter, suffixes) -> Counter:
    return Counter({key: count for key, count in baseline.items() if Path(key[0]).suffix.lower() in suffixes})


def expect_none(title: str, rows: Counter) -> None:
    if rows:
        listed = "\n".join(f"{path}\t{digest}\t{count}" for (path, digest), count in sorted(rows.items()))
        pytest.fail(f"{title} ({len(rows)}):\n{listed}", pytrace=False)


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_baseline_file_is_in_the_new_test_tree_and_lists_existing_sources(tools, name):
    path = REPO / tools[name].BASELINE

    rows = tools[TOOL_NAMES[0]].load_baseline(path.read_text(encoding="utf-8"))

    assert path.parent == BASELINE_FOLDER
    # A fully cleaned baseline has only its header.
    assert path.is_file()
    assert sorted({source for source, _digest in rows if not (REPO / source).is_file()}) == []


def test_korean_baseline_rows_of_python_sql_and_markdown_sources_are_not_stale(tools):
    korean = tools["korean_comment_baseline"]
    suffixes = {".py", ".sql", ".md"}
    baseline = korean.load_baseline((REPO / korean.BASELINE).read_text(encoding="utf-8"))

    # Without the JavaScript literals fewer quoted texts are exempt, so this finds at least what
    # the full scan finds: a baseline row that is missing here is stale for the tool as well.
    found = korean.counts(korean.scan_sources(local_sources(korean, suffixes, korean.HANGUL)))

    expect_none("stale Korean baseline rows", local_rows(baseline, suffixes) - found)


def test_internal_reference_baseline_rows_of_python_sources_are_not_stale(tools):
    korean, internal = tools["korean_comment_baseline"], tools["internal_comment_baseline"]
    baseline = local_rows(korean.load_baseline((REPO / internal.BASELINE).read_text(encoding="utf-8")), {".py"})
    sources = {path: text for path, text in local_sources(korean, {".py"}, internal.INTERNAL_ID).items()
               if not internal.excluded(path)}

    found = korean.counts(internal.scan_sources(sources))

    expect_none("stale internal-reference baseline rows", baseline - found)


def test_new_test_tree_and_run_tool_add_no_baseline_rows(tools):
    korean, internal = tools["korean_comment_baseline"], tools["internal_comment_baseline"]
    paths = [*sorted((REPO / "server" / "tests").rglob("*.py")), TOOLS / "test_run.py"]
    sources = {path.relative_to(REPO).as_posix(): path.read_text(encoding="utf-8-sig") for path in paths}

    assert korean.scan_sources(sources) == []
    assert internal.scan_sources(sources) == []
