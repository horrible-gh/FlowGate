"""The arrows after cards go into a subflow, come out of it, or the subflow is taken away (``model.subflow_moves``)."""
import random

import pytest

from flowgate.flow.graph.model import subflow, subflow_moves

TYPES = {"r": "document", "s": "subflow", "j": "join", "start": "subflow_start", "end": "subflow_end"}


def of_chains(chains):
    lines = [chain.split() for chain in chains]
    return (list(dict.fromkeys(alias for line in lines for alias in line)),
            list(dict.fromkeys(pair for line in lines for pair in zip(line, line[1:]))))


def record_of(main, inside=("start end",)):
    """A definition from chains of card names (``"r s b"``): ``s`` is the subflow card, ``j`` a join card."""
    nodes, edges = [], []
    for canvas, chains in ((None, main), ("s", inside)):
        names, arrows = of_chains(chains)
        nodes += [{"node_key": name, "node_type": TYPES.get(name.rstrip("0123456789"), "custom"), "subflow_key": canvas}
                  for name in names]
        edges += [{"edge_id": f"{a}-{b}", "source": a, "target": b, "condition": None} for a, b in arrows]
    return {"nodes": nodes, "edges": edges}


def chart(drawing):
    """The two canvases of a drawing: ``"a>b"`` for an arrow, the name alone for a card without one."""
    live = drawing.live()
    linked = {end for a in live for end in (a.source, a.target)}
    return tuple({name.removeprefix("tmp_") for name in
                  [key for key, at in drawing.canvas.items() if at == canvas and key not in linked]
                  + [f"{a.source}>{a.target.removeprefix('tmp_')}" for a in live if drawing.canvas[a.source] == canvas]}
                 for canvas in (None, "s"))


def edited(edit, record, *args, **told):
    drawing = subflow_moves.Drawing(record, **told)
    edit(drawing, subflow.frames(record["nodes"])["s"], *args)
    drawing.finish()
    return drawing


ONE = ("start a end",)
TWO = ("start a end", "start c end")
EMPTY = ("start end",)
INTO = {
    "right after the subflow": (["r s x b"], ONE, "x", "r>s s>b", "start>a a>x x>end"),
    "right after a subflow with two ends": (
        ["r s x b"], TWO, "x", "r>s s>b", "start>a start>c a>join1 c>join1 join1>x x>end"),
    "right after an empty subflow": (["r s x b"], EMPTY, "x", "r>s s>b", "start>x x>end"),
    "the last card after the subflow": (["r s x"], ONE, "x", "r>s", "start>a a>x x>end"),
    "right before the subflow": (["r x s b"], ONE, "x", "r>s s>b", "start>x x>a a>end"),
    "right before a subflow with two first cards": (
        ["r x s b"], TWO, "x", "r>s s>b", "start>x x>a x>c a>end c>end"),
    "linked to another card": (["r x b s"], ONE, "x", "r>b b>s", "start>a a>end start>x x>end"),
    "linked behind the subflow": (["r s b x c"], ONE, "x", "r>s s>b b>c", "start>a a>end start>x x>end"),
    "without an arrow into an empty subflow": (["r s b", "x"], EMPTY, "x", "r>s s>b", "start>x x>end"),
    "without an arrow beside other cards": (["r s b", "x"], ONE, "x", "r>s s>b", "start>a a>end x"),
    "in the place of a subflow without an arrow": (["r x b", "s"], EMPTY, "x", "r>s s>b", "start>x x>end"),
    "two in a row after the subflow": (["r s x y b"], ONE, "x y", "r>s s>b", "start>a a>x x>y y>end"),
    "two in a row linked elsewhere": (["r x y b s"], ONE, "y x", "r>b b>s", "start>a a>end start>x x>y y>end"),
    "one before and one after": (["r x s y b"], ONE, "x y", "r>s s>b", "start>x x>a a>y y>end"),
    "one before and one after an empty subflow": (["r x s y b"], EMPTY, "x y", "r>s s>b", "start>x x>y y>end"),
    "side by side after the subflow": (
        ["r s x j b", "s y j"], ONE, "x y", "r>s s>j j>b", "start>a a>x a>y x>end y>end"),
    "two without an arrow, linked to each other": (["r s b", "x y"], EMPTY, "x y", "r>s s>b", "start>x x>y y>end"),
}


@pytest.mark.parametrize("main, inside, cards, main_after, inside_after", INTO.values(), ids=INTO)
def test_cards_go_into_a_subflow(main, inside, cards, main_after, inside_after):
    drawing = edited(subflow_moves.put_in, record_of(main, inside), cards.split())

    assert chart(drawing) == (set(main_after.split()), set(inside_after.split()))


def test_a_discarded_card_without_an_arrow_gets_none():
    drawing = edited(subflow_moves.put_in, record_of(["r s b", "x"]), ["x"], ["x"])

    assert chart(drawing) == ({"r>s", "s>b"}, {"start>end", "x"})


OUT_OF = {
    "the first card": (("start x y end",), "x", "r>x x>s s>b", "start>y y>end"),
    "a later card": (("start x y end",), "y", "r>s s>y y>b", "start>x x>end"),
    "a card in the middle": (("start x y z end",), "y", "r>s s>y y>b", "start>x x>z z>end"),
    "a card without an arrow": (("start x end", "z"), "z", "r>s s>b z", "start>x x>end"),
    "the only card": (("start x end",), "x", "r>x x>s s>b", "start>end"),
    "every card": (("start x y end",), "x y", "r>x x>y y>s s>b", "start>end"),
    "the first and the last card": (("start x y z end",), "x z", "r>x x>s s>z z>b", "start>y y>end"),
    "two in a row at the end": (("start x y z end",), "z y", "r>s s>y y>z z>b", "start>x x>end"),
    "a card and one it leads to that does not reach the end": (
        ("start x end", "x z"), "x z", "r>x x>s s>b z", "start>end"),
}


@pytest.mark.parametrize("inside, cards, main_after, inside_after", OUT_OF.values(), ids=OUT_OF)
def test_cards_come_out_of_a_subflow(inside, cards, main_after, inside_after):
    drawing = edited(subflow_moves.take_out, record_of(["r s b"], inside), cards.split())

    assert chart(drawing) == (set(main_after.split()), set(inside_after.split()))


@pytest.mark.parametrize("main, after", [
    (["r s b"], "r>b"), (["r s"], "r"), (["s"], ""), (["r s b", "r b"], "r>b"),
    (["r s b", "s c"], "r>b r>c"), (["r s b", "r c b"], "r>c c>b")],
    ids=["between two cards", "at the end", "alone", "joined already", "before two cards", "joined another way"])
def test_a_subflow_is_taken_away_with_its_cards(main, after):
    drawing = edited(subflow_moves.take_away, record_of(main, ("start x end", "y")))

    assert chart(drawing) == (set(after.split()), set())
    assert drawing.gone == {"s", "start", "end", "x", "y"}


def test_an_arrow_in_the_place_of_another_keeps_its_place():
    record = record_of(["r x b", "r c"], ONE)
    record["nodes"].append({"node_key": "s", "node_type": "subflow", "subflow_key": None})

    drawing = edited(subflow_moves.put_in, record, ["x"], order={"r-c": 1, "r-x": 2}, mainlines={"r": "x"})

    assert [(a.source, a.target, a.place) for a in drawing.new_arrows() if a.source == "r"] == [("r", "s", "r-x")]
    assert [a.target for a in drawing.out_of("r")] == ["s", "c"]


def test_an_arrow_keeps_its_condition():
    record = record_of(["r x b s"], ONE)
    record["edges"][0]["condition"] = "approved"

    drawing = edited(subflow_moves.put_in, record, ["x"])

    assert [a.condition for a in drawing.new_arrows() if (a.source, a.target) == ("r", "b")] == ["approved"]


def random_canvas(rng, names, first=None, last=None):
    """Arrows from earlier to later names only; a card that gets several of them is a join card."""
    chains, joins = [first] if first else [], set()
    for index, name in enumerate(names):
        before = [n for n in [first, *names[:index]] if n]
        picked = rng.sample(before, min(len(before), rng.choice((0, 1, 1, 1, 2))))
        joins |= {name} if len(picked) > 1 else set()
        chains += [name, *(f"{source} {name}" for source in picked)]
    if last:
        chains += [last, *(f"{n} {last}" for n in names if rng.random() < 0.5)]
    return chains, joins


def random_record(rng):
    main_names = [f"m{i}" for i in range(rng.randint(2, 6))]
    main_names.insert(rng.randint(0, len(main_names)), "s")
    main, joins = random_canvas(rng, main_names)
    inside, inner_joins = random_canvas(rng, [f"i{i}" for i in range(rng.randint(0, 5))], "start", "end")
    record = record_of(main, inside)
    for node in record["nodes"]:
        if node["node_key"] in (joins | inner_joins) - {"s"}:
            node["node_type"] = "join"
    return record


def assert_sound(drawing, before, moved, where):
    live = drawing.live()
    assert all(drawing.canvas[a.source] == drawing.canvas[a.target] for a in live), where
    assert len({(a.source, a.target) for a in live}) == len(live), where
    assert not any(drawing.reaches(a.target, a.source) for a in live), where
    for key, node_type in drawing.types.items():
        fed = len(drawing.into(key))
        assert node_type in ("join", "subflow_end") or fed <= max(1, len(before.into(key))), (key, where)
    for a in before.live():
        if a.source not in moved and a.target not in moved:
            assert drawing.reaches(a.source, a.target), (a, where)


def test_any_cards_moved_in_keep_their_links_and_close_no_circle():
    for seed in range(400):
        rng = random.Random(seed)
        record = random_record(rng)
        outside = [n["node_key"] for n in record["nodes"] if n["subflow_key"] is None and n["node_key"] != "s"]
        moved = rng.sample(outside, rng.randint(1, len(outside)))
        before = subflow_moves.Drawing(record)

        drawing = edited(subflow_moves.put_in, record, moved)

        assert_sound(drawing, before, set(moved), (seed, moved))
        for a in before.live():
            if {a.source, a.target} <= set(moved):
                assert drawing.reaches(a.source, a.target), (a, seed)


def test_any_cards_moved_out_keep_their_links_and_close_no_circle():
    for seed in range(400):
        rng = random.Random(seed)
        record = random_record(rng)
        inner = [n["node_key"] for n in record["nodes"] if n["node_key"].startswith("i")]
        if not inner:
            continue
        moved = rng.sample(inner, rng.randint(1, len(inner)))
        before = subflow_moves.Drawing(record)
        way = before.on_way(subflow.frames(record["nodes"])["s"])

        drawing = edited(subflow_moves.take_out, record, moved)

        assert_sound(drawing, before, set(moved), (seed, moved))
        for a in before.live():
            if {a.source, a.target} <= set(moved) and (a.source in way) == (a.target in way):
                assert drawing.reaches(a.source, a.target), (a, seed)
