"""``sql/queries/queries.json`` takes no new statement; the ones it holds are listed and may only go away.

The list is ``allowlist/structure/query_file_keys.txt``, one ``<key path joined by dots><TAB>1`` per statement.
"""
import json

from testkit.db import QUERIES_DIR

LIST = "query_file_keys"


def statement_keys(tree: dict, prefix: str = "") -> dict:
    """``{"group.name": 1}`` for every statement, however deep its group is."""
    found = {}
    for name, value in tree.items():
        found.update(statement_keys(value, f"{prefix}{name}.") if isinstance(value, dict) else {f"{prefix}{name}": 1})
    return found


def test_query_file_has_no_statement_the_list_does_not_hold(ratchet):
    ratchet.check(LIST, statement_keys(json.loads((QUERIES_DIR / "queries.json").read_text(encoding="utf-8"))))


def test_key_of_a_statement_is_its_path_joined_by_dots():
    assert statement_keys({"plain": "SELECT 1", "group": {"one": "SELECT 2", "inner": {"two": "SELECT 3"}},
                           "empty": {}}) == {"plain": 1, "group.one": 1, "group.inner.two": 1}


def test_statement_removed_from_the_file_and_the_list_is_accepted(tmp_path, ratchet):
    (tmp_path / f"{LIST}.txt").write_text("group.kept\t1\n", encoding="utf-8")

    assert type(ratchet)(tmp_path).problems(LIST, statement_keys({"group": {"kept": "SELECT 1"}})) == []


def test_added_statement_is_reported_at_any_depth(tmp_path, ratchet):
    (tmp_path / f"{LIST}.txt").write_text("plain\t1\ngroup.kept\t1\n", encoding="utf-8")
    found = statement_keys({"plain": "SELECT 1", "group": {"kept": "SELECT 2", "added": "SELECT 3",
                                                           "inner": {"added": "SELECT 4"}}})

    assert type(ratchet)(tmp_path).problems(LIST, found) == ["+ group.added\t1", "+ group.inner.added\t1"]


def test_statement_taking_the_place_of_a_removed_one_is_reported(tmp_path, ratchet):
    (tmp_path / f"{LIST}.txt").write_text("group.old\t1\n", encoding="utf-8")

    assert type(ratchet)(tmp_path).problems(LIST, statement_keys({"group": {"new": "SELECT 1"}})) == [
        "+ group.new\t1", "- group.old"]
