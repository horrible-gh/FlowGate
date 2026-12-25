"""Where the cards that change their canvas are drawn (``model.subflow_places``)."""
import pytest

from flowgate.flow.graph.model import subflow, subflow_moves
from flowgate.flow.graph.model.subflow_places import places

MAIN = {"r": (0.0, 0.0), "s": (260.0, 0.0), "x": (520.0, 0.0), "y": (520.0, 160.0), "b": (780.0, 0.0)}
INSIDE = {"start": (0.0, 0.0), "a": (260.0, 0.0), "end": (520.0, 0.0)}


def record_of(main_arrows, inside_arrows):
    types = {"r": "document", "s": "subflow", "start": "subflow_start", "end": "subflow_end"}
    return {"nodes": [{"node_key": key, "node_type": types.get(key, "custom"), "subflow_key": canvas}
                      for canvas, drawn in ((None, MAIN), ("s", INSIDE)) for key in drawn],
            "edges": [{"edge_id": pair, "source": pair.split(">")[0], "target": pair.split(">")[1]}
                      for pair in (*main_arrows.split(), *inside_arrows.split())]}


def moved(edit, record, cards, into):
    frame = subflow.frames(record["nodes"])["s"]
    drawing = subflow_moves.Drawing(record)
    edit(drawing, frame, cards)
    drawing.finish()
    return places(drawing, frame, cards, MAIN, INSIDE, into)


@pytest.mark.parametrize("arrows, cards, at", [
    ("r>s s>x x>b", ["x"], {"x": (520.0, 160.0)}),
    ("r>x x>s s>b", ["x"], {"x": (0.0, 160.0)}),
    ("r>x x>b b>s", ["x"], {"x": (260.0, 160.0)}),
    ("r>s s>b", ["x"], {"x": (260.0, 160.0)}),
    ("r>s s>x x>y y>b", ["x", "y"], {"x": (520.0, 160.0), "y": (520.0, 320.0)}),
], ids=["beside the card it goes on from", "beside the card it leads to", "beside the start card",
        "below the others without an arrow", "together as they were"])
def test_a_card_goes_to_free_room_inside(arrows, cards, at):
    assert moved(subflow_moves.put_in, record_of(arrows, "start>a a>end"), cards, True) == at


def test_a_card_comes_out_below_the_subflow_card():
    assert moved(subflow_moves.take_out, record_of("r>s s>b", "start>a a>end"), ["a"], False) == {"a": (260.0, 160.0)}


def test_a_new_join_card_stands_between_the_cards_it_joins_and_the_moved_one():
    record = record_of("r>s s>x x>b", "start>a a>end")
    record["nodes"].append({"node_key": "c", "node_type": "custom", "subflow_key": "s"})
    record["edges"] += [{"edge_id": "start>c", "source": "start", "target": "c"},
                        {"edge_id": "c>end", "source": "c", "target": "end"}]
    frame = subflow.frames(record["nodes"])["s"]
    drawing = subflow_moves.Drawing(record)
    subflow_moves.put_in(drawing, frame, ["x"])

    out = places(drawing, frame, ["x"], MAIN, {**INSIDE, "c": (260.0, 160.0)}, True)

    assert out == {"tmp_join1": (520.0, 160.0), "x": (780.0, 160.0)}
