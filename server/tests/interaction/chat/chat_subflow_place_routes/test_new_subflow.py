"""A chat places a subflow on the main canvas and adds lines inside it."""
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import named
from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures


def test_a_subflow_goes_on_the_main_canvas_and_a_line_inside_it(place, flow, root_doc):
    made = place(cards=[{"label": "Before"}, {"kind": "subflow", "label": "Login"}])
    card = made["cards"][1]
    keys = {"r": made["root"]["node_key"], "g": made["gate"]["node_key"], "a": made["cards"][0]["node_key"],
            "s": card["node_key"], "start": card["start_node_key"], "end": card["end_node_key"]}

    assert (card["label"], card["node_type"], card["doc_type"]) == ("Login", "subflow", None)
    assert flow_graph.chart(flow, keys) == ({"r>a", "a>s", "s>g"}, {"start>end"})

    inside = place(subflow=keys["s"], cards=[{"label": "One"}, {"label": "Two", "doc_type": "N"}])

    assert (inside["subflow"], inside["after"], inside["gate"], inside["root"]) == (keys["s"], keys["start"], None, None)
    assert all(card["roles"] and card["instruction"]["doc_id"] for card in inside["cards"])
    assert flow_graph.chart(flow, named(keys, inside, "one", "two")) == (
        {"r>a", "a>s", "s>g"}, {"start>one", "one>two", "two>end"})


def test_the_default_name_follows_the_language_and_no_role_is_taken(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    answer = place(cards=[{"kind": "subflow"}], after=keys["b"], gate=False)

    assert answer["cards"][0]["label"] in ("서브플로우", "Subflow", "サブフロー") and answer["defaults_used"] == []
    assert flow_graph.chart(flow, named(keys, answer, "n"))[0] == {"r>s", "s>b", "b>n"}


def test_several_lines_run_to_the_end_card_without_a_join(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    answer = place(subflow=keys["s"], cards=[{"label": "A"}, {"label": "B"}], links=[
        {"source": "$after", "target": "card:0"}, {"source": "$after", "target": "card:1"},
        {"source": "card:0", "target": "$end"}, {"source": "card:1", "target": "$end"}])

    assert flow_graph.chart(flow, named(keys, answer, "x", "y")) == (
        {"r>s", "s>b"}, {"start>x", "start>y", "x>end", "y>end"})
