"""The title of a root converted between requirement and bug."""
import pytest

from flowgate.shared.root_titles import TITLE_MAX_LEN, converted_title

NAMES = {"ko": ("요구사항", "버그"), "ja": ("要件", "バグレポート"), "en": ("Requirement", "Bug")}
DIRECTIONS = [("R", "B", 0, 1), ("B", "R", 1, 0)]


@pytest.mark.parametrize("locale", NAMES)
@pytest.mark.parametrize("old_type, new_type, old, new", DIRECTIONS, ids=["to-bug", "to-requirement"])
def test_default_name_and_suffix_follow_the_new_type_in_the_title_language(locale, old_type, new_type, old, new):
    before, after = NAMES[locale][old], NAMES[locale][new]

    assert converted_title(before, old_type, new_type) == after
    assert converted_title(f"My card · {before}", old_type, new_type) == f"My card · {after}"
    assert converted_title(f"A · {before} · {before}", old_type, new_type) == f"A · {before} · {after}"


@pytest.mark.parametrize("title, old_type, new_type", [
    ("Login error", "R", "B"),
    ("requirement", "R", "B"),
    ("Requirement ", "R", "B"),
    ("Requirement of login", "R", "B"),
    ("Login - Requirement", "R", "B"),
    ("Login·Requirement", "R", "B"),
    ("Bug in login", "B", "R"),
    ("バグ", "B", "R"),
    ("Bug", "R", "B"),                  # the default of the other type, not of the old one
    ("요구사항", "B", "R"),
    ("Requirement", "R", "R"),
    ("Requirement", "M", "B"),
    ("", "R", "B"),
    (None, "R", "B"),
])
def test_a_title_that_is_not_the_old_default_stays(title, old_type, new_type):
    assert converted_title(title, old_type, new_type) == title


@pytest.mark.parametrize("old_type, new_type, old, new, kept, kept_after", [
    ("R", "B", "요구사항", "버그", 93, 93),
    ("B", "R", "버그", "요구사항", 95, 93),
    ("R", "B", "Requirement", "Bug", 86, 86),
    ("B", "R", "Bug", "Requirement", 94, 86),
    ("R", "B", "要件", "バグレポート", 95, 91),
    ("B", "R", "バグレポート", "要件", 91, 91),
])
def test_label_is_cut_so_the_new_title_fits(old_type, new_type, old, new, kept, kept_after):
    title = "x" * kept + f" · {old}"
    assert len(title) == TITLE_MAX_LEN

    assert converted_title(title, old_type, new_type) == "x" * kept_after + f" · {new}"


def test_a_long_title_a_person_wrote_is_not_cut():
    title = "x" * (TITLE_MAX_LEN + 20)

    assert converted_title(title, "R", "B") == title
