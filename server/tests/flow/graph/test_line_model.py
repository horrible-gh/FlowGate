"""Flow lines of a definition (``model.line_model``): line numbers follow the arrows' connection order, the "continue
the line" choice renumbers lines not pinned, and a plain card fed by two lines is a violation. Pure: no database."""
from flowgate.flow.graph.model import line_model


def nodes(*keys, join=()):
    return [{"node_key": key, "node_type": "join" if key in join else "custom"} for key in keys]


def edges(*pairs):
    return [{"edge_id": f"e{index}", "source": s, "target": t} for index, (s, t) in enumerate(pairs, start=1)]


def test_a_single_arrow_keeps_the_start_line():
    lines = line_model.compute(nodes("r", "a", "b"), edges(("r", "a"), ("a", "b")))

    assert {key: lines.line_of[key] for key in ("r", "a", "b")} == {"r": 1, "a": 1, "b": 1}
    assert lines.violations == []


def test_the_second_arrow_of_a_branch_starts_line_two():
    lines = line_model.compute(nodes("r", "a", "b"), edges(("r", "a"), ("r", "b")))

    assert (lines.line_of["a"], lines.line_of["b"]) == (1, 2)
    assert lines.node_block("b") == {"line_no": 2, "suffix": "_02", "head": True, "pinned": False}


def test_the_arrow_connected_first_continues_the_line_whatever_the_listed_order():
    lines = line_model.compute(nodes("r", "a", "b"), edges(("r", "a"), ("r", "b")), order={"e2": 1, "e1": 2})

    assert (lines.line_of["b"], lines.line_of["a"]) == (1, 2)


def test_continue_the_line_renumbers_the_lines_not_pinned():
    lines = line_model.compute(nodes("r", "a", "b"), edges(("r", "a"), ("r", "b")), mainlines={"r": "b"})

    assert (lines.line_of["b"], lines.line_of["a"]) == (1, 2)
    assert lines.as_wire()["mainlines"] == [{"source": "r", "target": "b"}]


def test_a_pinned_line_keeps_its_number():
    lines = line_model.compute(nodes("r", "a", "b"), edges(("r", "a"), ("r", "b")), mainlines={"r": "b"},
                               pins={2: "b"})

    assert lines.line_of["b"] == 2


def test_a_plain_card_fed_by_two_lines_is_a_violation_and_a_join_card_is_not():
    pairs = (("r", "a"), ("r", "b"), ("a", "c"), ("b", "c"))

    plain = line_model.compute(nodes("r", "a", "b", "c"), edges(*pairs))
    joined = line_model.compute(nodes("r", "a", "b", "c", join=("c",)), edges(*pairs))

    assert [violation["node_key"] for violation in plain.violations] == ["c"]
    assert joined.violations == []


def test_a_violation_already_there_without_a_new_arrow_stays_allowed():
    pairs = (("r", "a"), ("r", "b"), ("a", "c"), ("b", "c"))
    before = line_model.compute(nodes("r", "a", "b", "c"), edges(*pairs))
    after = line_model.compute(nodes("r", "a", "b", "c", "d"), edges(*pairs, ("c", "d")))

    assert line_model.new_violations(after, before, {("c", "d")}) == []
    assert [v["node_key"] for v in line_model.new_violations(after, before, {("b", "c")})] == ["c"]


def test_line_suffixes_name_the_branch_of_each_line():
    assert [line_model.line_suffix(number) for number in (None, 1, 2, 12)] == [None, None, "_02", "_12"]
