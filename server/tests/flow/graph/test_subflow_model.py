"""``model.subflow`` and the lines of a definition with subflows: how the stored cards become the run graph, what a
subflow card counts, and which line the cards after it are on."""
import pytest

from flowgate.flow.graph.model import line_model, subflow, subflow_lines


def node(key, node_type="custom", inside=None):
    return {"node_key": key, "node_type": node_type, "label": key, **({"subflow_key": inside} if inside else {})}


def arrows(*pairs):
    return [{"edge_id": f"{source}>{target}", "source": source, "target": target, "condition": None}
            for source, target in pairs]


def inside(key, *cards):
    """The start card, ``cards`` and the end card of subflow ``key``."""
    return [node(f"{key}.start", "subflow_start", key), *(node(card, inside=key) for card in cards),
            node(f"{key}.end", "subflow_end", key)]


def record(nodes, *pairs):
    return {"nodes": nodes, "edges": arrows(*pairs)}


def pairs_of(definition):
    return [(e["source"], e["target"]) for e in definition["edges"]]


def keys_of(definition):
    return [n["node_key"] for n in definition["nodes"]]


MAIN = [node("a"), node("s", "subflow"), node("b")]


def test_a_subflow_card_is_replaced_by_its_start_and_end():
    drawn = record(MAIN + inside("s", "x"), ("a", "s"), ("s", "b"), ("s.start", "x"), ("x", "s.end"))

    run = subflow.expand(drawn)

    assert keys_of(run) == ["a", "b", "s.start", "x", "s.end"]
    assert pairs_of(run) == [("a", "s.start"), ("s.end", "b"), ("s.start", "x"), ("x", "s.end")]
    assert [e["edge_id"] for e in run["edges"]] == [e["edge_id"] for e in drawn["edges"]]


def test_two_subflows_in_a_row_are_joined_end_to_start():
    drawn = record([node("s", "subflow"), node("t", "subflow"), *inside("s"), *inside("t")],
                   ("s", "t"), ("s.start", "s.end"), ("t.start", "t.end"))

    assert pairs_of(subflow.expand(drawn))[0] == ("s.end", "t.start")


@pytest.mark.parametrize("extra", [("s.start", "y"), ("y", "s.end"), ("y", "z")],
                         ids=["does not reach the end", "not reached from the start", "neither"])
def test_a_card_off_the_way_from_start_to_end_is_left_out(extra):
    drawn = record(MAIN + inside("s", "x", "y", "z"), ("s.start", "x"), ("x", "s.end"), extra)

    run = subflow.expand(drawn)

    assert not {"y", "z"} & set(keys_of(run))
    assert pairs_of(run) == [("s.start", "x"), ("x", "s.end")]
    assert {"y", "z"} <= set(keys_of(subflow.expand(drawn, keep_unconnected=True)))


@pytest.mark.parametrize("pairs", [(), (("s.start", "x"),)], ids=["no arrow", "an arrow that ends inside"])
def test_a_subflow_nothing_leads_through_is_passed(pairs):
    run = subflow.expand(record(MAIN + inside("s", "x"), ("a", "s"), ("s", "b"), *pairs))

    assert keys_of(run) == ["a", "b", "s.start", "s.end"]
    assert pairs_of(run) == [("a", "s.start"), ("s.end", "b"), ("s.start", "s.end")]
    assert run["edges"][-1]["edge_id"] == "pass:s"


def test_expanding_changes_nothing_without_a_subflow_and_the_second_time():
    plain = record([node("a"), node("b")], ("a", "b"))
    once = subflow.expand(record(MAIN + inside("s", "x"), ("a", "s"), ("s.start", "x"), ("x", "s.end")))

    assert subflow.expand(plain) is plain
    assert subflow.expand(once) is once


def test_progress_counts_only_the_cards_on_the_way():
    drawn = record(MAIN + inside("s", "x", "y", "gone", "loose"), ("s.start", "x"), ("x", "y"), ("y", "gone"),
                   ("gone", "s.end"))
    frame = subflow.frames(drawn["nodes"])["s"]

    told = subflow.progress(frame, drawn["edges"], {"x": "done", "gone": "done", "loose": "done"},
                            discarded=["gone"])

    assert told == {"cards": 2, "done": 1, "state": "waiting"}


@pytest.mark.parametrize("statuses, attention, discarded, state", [
    ({"loose": "open"}, [], [], "running"),
    ({"loose": "review", "s.end": "done"}, [], [], "running"),
    ({"loose": "open"}, ["loose"], [], "intervention"),
    ({"x": "open", "loose": "open"}, ["loose"], [], "intervention"),
    ({"loose": "open"}, ["loose"], ["loose"], "waiting"),
], ids=["open", "in review", "needs a person", "needs a person beside a running card", "discarded"])
def test_a_card_off_the_way_tells_the_state_but_is_not_counted(statuses, attention, discarded, state):
    drawn = record(MAIN + inside("s", "x", "loose"), ("s.start", "x"), ("x", "s.end"))
    frame = subflow.frames(drawn["nodes"])["s"]

    told = subflow.progress(frame, drawn["edges"], statuses, attention, discarded)

    assert told == {"cards": 1, "done": 0, "state": state}


@pytest.mark.parametrize("statuses, attention, state", [
    ({}, [], "waiting"),
    ({"x": "done", "y": "done"}, [], "waiting"),
    ({"x": "done", "y": "done", "s.end": "done"}, [], "done"),
    ({"x": "done", "y": "review"}, [], "running"),
    ({"x": "open", "s.end": "done"}, [], "running"),
    ({"x": "open", "y": "open"}, ["y"], "intervention"),
])
def test_the_first_state_that_holds_is_told(statuses, attention, state):
    drawn = record(MAIN + inside("s", "x", "y"), ("s.start", "x"), ("s.start", "y"), ("x", "s.end"), ("y", "s.end"))
    frame = subflow.frames(drawn["nodes"])["s"]

    assert subflow.progress(frame, drawn["edges"], statuses, attention)["state"] == state
    assert state in subflow.STATES


@pytest.mark.parametrize("statuses, attention, conflicts, state", [
    ({"s.end": "open", "x": "open"}, ["x"], ["s.end"], "conflict"),
    ({"x": "review", "y": "open"}, ["x", "y"], ["x"], "conflict"),
    ({"s.end": "open", "x": "open"}, ["x"], [], "merging"),
    ({"s.end": "open"}, ["s.end"], [], "intervention"),
    ({"s.end": "done", "x": "open"}, ["x"], [], "intervention"),
    ({"s.end": "done", "x": "open"}, [], [], "running"),
], ids=["conflict over merging", "conflict over intervention", "merging over intervention", "stopped merge",
        "intervention over running", "running over done"])
def test_the_higher_of_two_states_is_told(statuses, attention, conflicts, state):
    drawn = record(MAIN + inside("s", "x", "y"), ("s.start", "x"), ("s.start", "y"), ("x", "s.end"), ("y", "s.end"))
    frame = subflow.frames(drawn["nodes"])["s"]

    assert subflow.progress(frame, drawn["edges"], statuses, attention, conflicts=conflicts)["state"] == state
    # a discarded card tells nothing, whatever stopped it
    assert subflow.progress(frame, drawn["edges"], statuses, attention, frame.members, conflicts)["state"] == (
        "done" if statuses.get("s.end") == "done" else "waiting")


@pytest.mark.parametrize("discarded, waits", [
    ([], {}),
    (["y"], {"s.end": {"s.start", "x"}}),
    (["x", "y"], {"s.end": {"s.start"}}),
    (["s.start", "x", "y", "s.end"], {}),
], ids=["none", "one card", "every card", "the whole subflow"])
def test_an_end_card_waits_for_the_cards_beside_a_discarded_one(discarded, waits):
    rows = {n["node_key"]: n for n in inside("s", "x", "y")}

    assert subflow.end_waits(rows, discarded) == waits


def test_missing_frames_names_what_the_cards_inside_need():
    whole = MAIN + inside("s", "x")

    assert subflow.missing_frames([node("a"), node("x", inside="s")], whole) == ["s", "s.start", "s.end"]
    assert subflow.missing_frames(whole, whole) == []
    assert subflow.missing_frames([node("a")], whole) == []


def test_the_end_card_takes_several_lines_and_stays_on_the_line_of_the_start():
    drawn = record([node("a"), node("m"), node("s", "subflow"), node("b"), *inside("s", "x", "y")],
                   ("a", "m"), ("a", "s"), ("s", "b"), ("s.start", "x"), ("s.start", "y"), ("x", "s.end"),
                   ("y", "s.end"))

    lines = subflow_lines.compute(drawn["nodes"], drawn["edges"])

    assert lines.line_of["m"] == 1
    assert {lines.line_of[key] for key in ("s", "s.start", "x", "s.end", "b")} == {2}
    assert lines.line_of["y"] == 3
    assert lines.violations == []
    assert lines.node_block("s")["head"] and not lines.node_block("b")["head"]


def test_a_subflow_with_one_way_through_does_not_fall_back_to_the_line_before_the_branch():
    drawn = record([node("a"), node("m"), node("s", "subflow"), node("b"), *inside("s", "x")],
                   ("a", "m"), ("a", "s"), ("s", "b"), ("s.start", "x"), ("x", "s.end"))

    assert subflow_lines.compute(drawn["nodes"], drawn["edges"]).line_of["b"] == 2


def test_a_plain_card_fed_by_two_lines_is_told_by_its_stored_name():
    fed_subflow = record([node("a"), node("m"), node("n"), node("s", "subflow"), *inside("s")],
                         ("a", "m"), ("a", "n"), ("m", "s"), ("n", "s"), ("s.start", "s.end"))
    fed_inside = record([node("a"), node("s", "subflow"), *inside("s", "x", "y", "z")],
                        ("a", "s"), ("s.start", "x"), ("s.start", "y"), ("x", "z"), ("y", "z"))

    def violating(drawn, **options):
        return subflow_lines.compute(drawn["nodes"], drawn["edges"], **options).violating_keys()

    assert violating(fed_subflow) == {"s"}
    assert violating(fed_inside) == set()                          # no run takes the card yet
    assert violating(fed_inside, keep_unconnected=True) == {"z"}


def test_a_line_choice_on_the_subflow_card_moves_the_line_after_it():
    drawn = record([node("a"), node("s", "subflow"), node("b"), node("c"), *inside("s", "x")],
                   ("a", "s"), ("s", "b"), ("s", "c"), ("s.start", "x"), ("x", "s.end"))

    lines = subflow_lines.compute(drawn["nodes"], drawn["edges"], {"s": "c"})

    assert (lines.line_of["c"], lines.line_of["b"]) == (1, 2)
    assert lines.mainlines == {"s": "c"}
    assert lines.continues("s", "c", "s>c") and not lines.continues("s", "b", "s>b")


def test_an_unlinked_subflow_moves_no_line_number():
    linked = record([node("a"), node("m"), node("n")], ("a", "m"), ("a", "n"))
    beside = record([node("s", "subflow"), *linked["nodes"], *inside("s", "x")], ("a", "m"), ("a", "n"),
                    ("s.start", "x"), ("x", "s.end"))

    lines = subflow_lines.compute(beside["nodes"], beside["edges"])

    assert {key: lines.line_of[key] for key in ("a", "m", "n")} == line_model.compute(
        linked["nodes"], linked["edges"]).line_of
    assert lines.line_of["s"] is None


def test_each_canvas_lists_only_its_own_lines():
    drawn = record(MAIN + inside("s", "x", "y"), ("a", "s"), ("s", "b"), ("s.start", "x"), ("s.start", "y"),
                   ("x", "s.end"), ("y", "s.end"))
    lines = subflow_lines.compute(drawn["nodes"], drawn["edges"])

    main = subflow_lines.canvas_wire(lines, drawn["nodes"], None)
    inner = subflow_lines.canvas_wire(lines, drawn["nodes"], "s")

    assert [(line["line_no"], line["head_node_key"], line["edge_ids"]) for line in main["lines"]] == [
        (1, "a", ["a>s", "s>b"])]
    assert [(line["line_no"], line["head_node_key"]) for line in inner["lines"]] == [(1, None), (2, "y")]
    assert main["mainlines"] == [] and inner["mainlines"] == [{"source": "s.start", "target": "x"}]
