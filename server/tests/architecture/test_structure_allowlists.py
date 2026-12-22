"""The shrink-only comparison behind ``allowlist/structure/*.txt``, and the shape of those files."""
import pytest

RULES = {
    "duplicate_definitions", "event_loop_blocking", "import_cycles", "import_direction",
    "internal_comment_rows", "korean_comment_rows", "port_stdlib_imports", "query_file_keys",
}
# Baselines of the restored structure checks live one folder down: allowlist/structure/restored/.
RESTORED_RULES = {
    "document_raw_writes", "foreign_keys_without_index", "icon_attribution_gaps",
    "migration_shared_ordinals", "worker_write_routes_unreviewed",
}


@pytest.fixture
def ratchet_in(tmp_path, ratchet):
    """``ratchet_in("a<TAB>2")``: a ratchet whose rule ``rule`` has that list (no list when the text is None)."""
    def make(text: "str | None"):
        if text is not None:
            (tmp_path / "rule.txt").write_text(text, encoding="utf-8")
        return type(ratchet)(tmp_path)

    return make


def test_findings_equal_to_the_list_pass(ratchet_in):
    assert ratchet_in("a\t2\nb\t1\n").problems("rule", {"a": 2, "b": 1}) == []


def test_comments_and_blank_lines_in_the_list_are_ignored(ratchet_in):
    assert ratchet_in("# why\n\na\t2\n").problems("rule", {"a": 2}) == []


def test_finding_the_list_does_not_hold_is_reported(ratchet_in):
    assert ratchet_in("a\t1\n").problems("rule", {"a": 1, "b": 3}) == ["+ b\t3"]


def test_finding_without_any_list_is_reported(ratchet_in):
    assert ratchet_in(None).problems("rule", {"a": 1}) == ["+ a\t1"]


def test_count_above_the_listed_count_is_reported(ratchet_in):
    assert ratchet_in("a\t2\n").problems("rule", {"a": 3}) == ["+ a\t3 (listed 2)"]


def test_entry_the_code_no_longer_has_must_be_removed(ratchet_in):
    assert ratchet_in("a\t2\n").problems("rule", {}) == ["- a"]


def test_count_that_fell_must_be_lowered(ratchet_in):
    assert ratchet_in("a\t2\n").problems("rule", {"a": 1}) == ["- a\t2 -> 1"]


def test_entry_bigger_than_in_the_committed_version_is_reported_although_it_matches_the_code(ratchet_in):
    assert ratchet_in("a\t2\nb\t1\n").problems("rule", {"a": 2, "b": 1}, previous_text="a\t1\n") == [
        "! a: 1 -> 2: the list may only shrink", "! b: 0 -> 1: the list may only shrink"]


def test_list_that_shrank_since_the_committed_version_passes(ratchet_in):
    assert ratchet_in("a\t1\n").problems("rule", {"a": 1}, previous_text="a\t2\nb\t1\n") == []


@pytest.mark.parametrize("text", ["no tab here\n", "a\tmany\n", "a\t0\n", "a\t1\na\t2\n", "\t3\n"])
def test_malformed_line_is_reported(ratchet_in, text):
    assert ratchet_in(text).problems("rule", {}) != []


def test_key_with_tabs_keeps_everything_before_the_last_tab(ratchet_in):
    assert ratchet_in("path\tdigest\t2\n").problems("rule", {"path\tdigest": 2}) == []


def test_check_fails_with_the_lines_to_change(ratchet_in):
    with pytest.raises(pytest.fail.Exception) as raised:
        ratchet_in("a\t1\n").check("rule", {"a": 1, "b": 1})

    assert "rule.txt (2 found)" in str(raised.value) and "+ b\t1" in str(raised.value)


def test_every_structure_allowlist_belongs_to_a_rule_and_is_well_formed(ratchet):
    files = sorted(ratchet.folder.glob("*.txt"))

    assert {path.stem for path in files} <= RULES
    assert [path.name for path in files if ratchet.parse(path.read_text(encoding="utf-8"))[1]] == []


def test_every_restored_allowlist_belongs_to_a_rule_and_is_well_formed(ratchet):
    files = sorted((ratchet.folder / "restored").glob("*.txt"))

    assert {path.stem for path in files} <= RESTORED_RULES
    assert [path.name for path in files if ratchet.parse(path.read_text(encoding="utf-8"))[1]] == []
