"""``projection.legacy_projector.project`` (no DB): a v0.1 sequence Flow keeps only live documents on the Canvas. A
cancelled or replaced root or slot result is drawn neither as a card nor as the end of a reference arrow."""
from flowgate.flow.graph.projection.legacy_projector import project

FLOW = "proj.none.0048"


def doc_id(seq, type_code):
    return f"{FLOW}.{seq:04d}-{type_code}"


def doc(seq, type_code, **extra):
    return {"doc_id": doc_id(seq, type_code), "type_code": type_code, "seq": seq, "title": f"{type_code} {seq}",
            "group_id": FLOW, "status": "open", "doc_review_status": "approved", **extra}


def slot_rows(*results):
    return [{"id": 10 + i, "item_seq": i + 1, "type": type_code, "label": f"{type_code} slot", "sort_order": i,
             "result_doc_id": result} for i, (type_code, result) in enumerate(results)]


def drawn(docs, root, rows):
    keys = {int(r["id"]): ((f"doc:{r['result_doc_id']}", "document") if r["result_doc_id"]
                           else (f"slot_{r['id']:012d}", "sequence_slot")) for r in rows}
    return project(FLOW, "v01", docs, {"id": 1, "doc_id": root}, rows, keys, set())


def arrows(out):
    return [(e["source"], e["target"], e["edge_class"]) for e in out.edges]


def test_a_cancelled_root_is_not_drawn_and_its_relations_go_outside():
    docs = [doc(1, "R", status="cancelled"), doc(2, "N", triggered_by=doc_id(1, "R"))]

    out = drawn(docs, doc_id(1, "R"), slot_rows(("N", doc_id(2, "N")), ("NR", None)))

    slot = "slot_000000000011"
    assert [n["node_key"] for n in out.nodes] == [f"doc:{doc_id(2, 'N')}", slot]
    assert out.chain == [f"doc:{doc_id(2, 'N')}", slot] and out.sequence_root_doc_id is None
    assert arrows(out) == [(f"doc:{doc_id(2, 'N')}", slot, "execution")]
    assert [(r["relation"], r["other_doc_id"]) for r in out.external_relations] == [("triggered_by", doc_id(1, "R"))]


def test_a_replaced_root_is_drawn_as_the_live_end_of_its_chain():
    docs = [doc(1, "R", superseded_by=doc_id(3, "R")), doc(2, "N", triggered_by=doc_id(1, "R")),
            doc(3, "R", doc_review_status="wf_in_progress")]

    out = drawn(docs, doc_id(1, "R"), slot_rows(("N", doc_id(2, "N"))))

    keys = [n["node_key"] for n in out.nodes]
    assert keys == [f"doc:{doc_id(3, 'R')}", f"doc:{doc_id(2, 'N')}"]
    assert out.chain == keys and out.free_docs == [] and out.sequence_root_doc_id == doc_id(3, "R")
    assert out.nodes[0]["document"]["supersedes"] == [doc_id(1, "R")]
    assert arrows(out) == [(f"doc:{doc_id(3, 'R')}", f"doc:{doc_id(2, 'N')}", "execution")]
    assert [r["other_doc_id"] for r in out.external_relations] == [doc_id(1, "R")]


def test_a_root_whose_replacement_is_cancelled_or_whose_row_is_missing_is_not_drawn():
    docs = [doc(1, "R", superseded_by=doc_id(3, "R")), doc(3, "R", status="cancelled")]

    assert drawn(docs, doc_id(1, "R"), []).nodes == []
    assert drawn([], doc_id(1, "R"), []).nodes == []


def test_a_slot_whose_result_is_gone_keeps_the_slot_without_the_document():
    docs = [doc(1, "R"), doc(2, "N", superseded_by=doc_id(4, "N")), doc(3, "M", target_id=doc_id(2, "N")),
            doc(4, "N", doc_review_status="pending_review"), doc(5, "T", status="cancelled")]

    out = drawn(docs, doc_id(1, "R"), slot_rows(("N", doc_id(2, "N")), ("T", doc_id(5, "T"))))

    by_key = {n["node_key"]: n for n in out.nodes}
    for key, label in ((f"doc:{doc_id(2, 'N')}", "N slot"), (f"doc:{doc_id(5, 'T')}", "T slot")):
        assert by_key[key]["origin"] == "sequence_slot" and by_key[key]["document"] is None
        assert by_key[key]["title"] == label
    assert out.free_docs == [f"doc:{doc_id(3, 'M')}", f"doc:{doc_id(4, 'N')}"]
    assert all(e["edge_class"] == "execution" for e in out.edges)
    assert [(r["node_key"], r["other_doc_id"]) for r in out.external_relations] == [
        (f"doc:{doc_id(3, 'M')}", doc_id(2, "N"))]
