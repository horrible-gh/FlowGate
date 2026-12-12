import pytest

from flowgate.shared import slug


@pytest.mark.parametrize("name, expected", [
    ("My Project", "my-project"),
    ("a  b", "a-b"),
    ("--x__y--", "x_y"),
    ("A_B__C", "a_b_c"),
    ("price$ list", "price-list"),
])
def test_name_is_converted_to_slug(name, expected):
    assert slug.project_name_to_slug(name) == expected


@pytest.mark.parametrize("name", ["a/b", "a\\b", "a:b", "a*b", "a?b", 'a"b', "a<b", "a>b", "a|b"])
def test_url_dangerous_character_is_rejected(name):
    with pytest.raises(ValueError, match="invalid characters"):
        slug.project_name_to_slug(name)


@pytest.mark.parametrize("name", ["a\tb", "a\nb", "a\rb"])
def test_whitespace_other_than_space_is_rejected(name):
    with pytest.raises(ValueError, match="whitespace"):
        slug.project_name_to_slug(name)


@pytest.mark.parametrize("name", ["__SYSTEM__", "__ALL__", ".", ".."])
def test_reserved_name_is_rejected(name):
    with pytest.raises(ValueError, match="reserved"):
        slug.project_name_to_slug(name)


@pytest.mark.parametrize("name", ["", "---", "한글", "!!!"])
def test_empty_result_is_rejected(name):
    with pytest.raises(ValueError, match="empty"):
        slug.project_name_to_slug(name)


def test_slug_at_maximum_length_is_accepted():
    assert slug.project_name_to_slug("a" * 50) == "a" * 50


def test_slug_over_maximum_length_is_rejected():
    with pytest.raises(ValueError, match="maximum length"):
        slug.project_name_to_slug("a" * 51)


@pytest.mark.parametrize("text, expected", [
    ("Hello World", "hello-world"),
    ("café", "cafe"),
])
def test_romanize_transliterates_to_slug(text, expected):
    assert slug.romanize_to_slug(text) == expected


def test_romanize_korean_gives_ascii_slug():
    result = slug.romanize_to_slug("프로젝트 하나")
    assert result and result.isascii()
    assert set(result) <= set("abcdefghijklmnopqrstuvwxyz0123456789-_")


def test_romanize_empty_text_is_rejected():
    with pytest.raises(ValueError, match="empty"):
        slug.romanize_to_slug("")
