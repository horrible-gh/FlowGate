"""Invalid placement requests are refused without changing the draft."""
from flowgate.flow.graph.store import definition_store
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures


def test_what_no_canvas_takes_is_refused_and_nothing_is_saved(place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end"])
    stored = definition_store.draft(flow_id)
    s, new = keys["s"], [{"label": "New"}]

    def reason(**body):
        error = place(422, **body)
        return error["code"], [(e["field"], e["reason"]) for e in error["params"].get("errors", [])]

    assert reason(subflow=s, cards=[{"kind": "subflow"}]) == ("subflow_nested", [])
    crossing = [{"subflow": s, "cards": new, "after": keys["b"]}, {"cards": new, "after": keys["a"]},
                {"subflow": s, "cards": new, "links": [{"source": keys["b"], "target": "card:0"}]}]
    assert {reason(**body)[0] for body in crossing} == {"subflow_link_crosses"}
    assert reason(subflow=s, cards=new, gate=True)[1] == [("gate", "not_applicable_inside_subflow")]
    assert reason(subflow=s, cards=new, layout={"wrap": "z"})[1] == [("layout.wrap", "not_applicable_inside_subflow")]
    assert reason(subflow=s, cards=new, after=keys["end"])[1] == [("after", "end_card_has_no_next_card")]
    assert reason(cards=[{"kind": "subflow", "doc_type": "T"}])[1] == [
        ("cards[0].doc_type", "not_applicable_to_subflow_card")]
    assert reason(cards=[{"kind": "gate"}])[1] == [("cards[0].kind", "not_one_of:join,subflow")]
    assert place(404, subflow=keys["b"], cards=new)["code"] == "subflow_not_found"
    assert definition_store.draft(flow_id) == stored
