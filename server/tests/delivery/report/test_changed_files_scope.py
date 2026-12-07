"""Reading the changed-files section of a report: the paths it declares and what is wrong with the list."""
import pytest

import flowgate.infra.db  # noqa: F401  (loads the packages in the app's order; scope alone hits a circular import)
from flowgate.delivery.report.commit import scope


def section(*lines, heading="## Changed Files"):
    return "\n".join(["# Report", "", heading, "", *lines, "", "## Next", "- ignored.py"])


@pytest.mark.parametrize("heading", ["## Changed Files", "### changed files", "## 변경 파일"])
def test_each_spelling_of_the_heading_opens_the_section(heading):
    result = scope.parse_reported_files(section("- server/app.py", "* docs/a.md", heading=heading))

    assert result.found is True and result.declared_none is False
    assert result.paths == ["server/app.py", "docs/a.md"]
    assert result.out_of_scope == [] and result.format_errors == []


def test_a_report_without_the_section_declares_nothing():
    result = scope.parse_reported_files("# Report\n\n- server/app.py\n")

    assert result.found is False and result.paths == []


@pytest.mark.parametrize("marker", ["없음", "none", "None", "N/A", "- none"])
def test_the_none_marker_declares_that_nothing_changed(marker):
    result = scope.parse_reported_files(section(marker))

    assert result.found is True and result.declared_none is True and result.paths == []


def test_paths_are_normalised_and_listed_once():
    result = scope.parse_reported_files(section(
        "- ./server/app.py", "- `server/app.py`", "- server//util/x.py — what changed", "- docs\\a.md"))

    assert result.paths == ["server/app.py", "server/util/x.py", "docs/a.md"]


@pytest.mark.parametrize("entry", ["/etc/passwd", "../outside.py", "C:/Windows/x.py", "a/../../b.py"])
def test_a_path_that_leaves_the_work_folder_is_out_of_scope(entry):
    result = scope.parse_reported_files(section(f"- {entry}"))

    assert result.out_of_scope == [entry] and result.paths == []


@pytest.mark.parametrize("line", ["- ", "- fixed the parser bug", "server/app.py", "1. server/app.py"])
def test_a_line_that_is_not_a_path_in_a_list_is_a_format_error(line):
    result = scope.parse_reported_files(section(line))

    assert result.paths == [] and len(result.format_errors) == 1


def test_the_error_text_follows_the_locale():
    korean = scope.parse_reported_files(section("server/app.py"))
    english = scope.parse_reported_files(section("server/app.py"), "en")

    assert "목록 형식이 아닌 줄" in korean.format_errors[0]
    assert english.format_errors == ["not a list-formatted line: server/app.py"]


def test_more_items_than_the_limit_are_flagged():
    lines = [f"- src/file{index}.py" for index in range(scope.MAX_ITEMS + 1)]

    result = scope.parse_reported_files(section(*lines), "en")

    assert len(result.paths) == scope.MAX_ITEMS + 1
    assert result.format_errors == [f"{scope.MAX_ITEMS + 1} items — at most {scope.MAX_ITEMS} are accepted."]
