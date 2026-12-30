"""Where the server puts a card of source changes: right after the last done card of the first line, in front of a card
that has started and is not done. That card keeps its state, its attempt and its work."""
import pytest

from flowgate.flow.card.settings import repository
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import draft_request
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.run import discard, editing
from flowgate.flow.graph.run.execution import fencing, workspace
from flowgate.flow.graph.run.recovery import basis, service as recovery
from flowgate.flow.graph.run.source_card import placement
from testkit.seed import (
    documents, flow_graph, flow_graph_pull, flow_graph_release as states, flow_graph_rewind as rewinds, flow_graph_work,
    flow_source_line, source_cards)

A, B, ONE, TWO = ({f"{name}.txt": f"{name}\n"} for name in ("a", "b", "one", "two"))


@pytest.fixture
def begin(client, project, flow, admin_user, git_remote):
    """``begin(main, inside, mode=, a=files)``: the run of the drawing with the named cards finished."""
    def go(main, inside=(), mode=None, **done):
        remote = git_remote("main")
        folder = rewinds.connected(project, flow, remote)
        work = flow_graph_work.begin(flow, admin_user, [main], inside, mode=mode)
        for field, value in (("auto_approve", False), ("merge_mode", "hold")) if "g" in work.keys else ():
            saved = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{work.keys['g']}/settings",
                                 json={"field": field, "value": value})
            assert saved.status_code == 200, saved.text
        for alias, files in done.items():
            work.finish(alias, files)
        return flow_source_line.Line(work, flow_graph_pull.Pulls(client, flow, folder, remote))

    return go


def pull(line):
    line.upstream("one.txt", "one\n")
    line.pull()


def order(line) -> str:
    names = {key: alias for alias, key in line.work.keys.items()}
    return " ".join(names[card["key"]] for card in source_cards.line(line.work.flow))


def kept(line, alias) -> tuple:
    """What the run stores of the card: its state and its attempts."""
    key = line.work.keys[alias]
    return (flow_graph.node_row(line.work.run_id, key),
            [row for row in rewinds.records()["graph_node_attempts"] if row["node_key"] == key])


@pytest.mark.parametrize("card, status", [
    ("b", "open"), ("b", "review"), ("b", "rejected"), ("g", "open"), ("g", "rejected")])
def test_a_pull_comes_in_front_of_a_stopped_card_and_leaves_it_as_it_is(begin, ai_starts, card, status):
    line = begin(f"r a {card} c", a=A)
    states.set_status(line.work.run_id, line.work.keys[card], status)
    before = kept(line, card)
    del ai_starts.jobs[:]

    pull(line)

    assert order(line) == f"r a pull {card} c"
    assert line.work.states() == {"r": "done", "a": "done", "pull": "done", card: status, "c": "pending"}
    assert kept(line, card) == before and ai_starts.jobs == []


def test_a_card_put_in_while_the_stop_gate_is_held_puts_no_started_card_back(begin, flow):
    line = begin("r a b c", a=A)
    before = kept(line, "b")

    with fencing.exclusive(flow["group_id"]):
        line.chat(TWO)

    assert order(line) == "r a chat b c" and kept(line, "b") == before


def test_a_pull_comes_in_front_of_a_subflow_the_run_went_into(begin):
    line = begin("r a s b", ["start x end"], a=A)
    before = kept(line, "x")

    pull(line)

    assert order(line) == "r a pull s b" and kept(line, "x") == before
    line.work.finish("x", {"x.txt": "x\n"})
    assert line.work.states()["b"] == "open" and line.texts() == {**A, **ONE, "x.txt": "x\n"}


def test_a_pull_does_not_wait_for_a_subflow_the_run_did_not_go_into(begin):
    line = begin("r a s b", ["start x end"], mode="step", a=A)
    states.held(line.work.run_id, "running")

    pull(line)

    assert order(line) == "r a pull s b"


def test_a_pull_comes_after_the_last_done_card_when_a_card_before_it_is_not_done(begin):
    line = begin("r a t b", a=A, t={})
    states.set_status(line.work.run_id, line.work.keys["a"], "open")

    pull(line)

    assert order(line) == "r a t pull b" and line.work.states()["a"] == "open"


def test_a_pull_comes_in_front_of_a_discarded_card(begin, flow, admin_user):
    line = begin("r a x b")
    with_flow_guard(flow["group_id"], lambda: repository.put(
        flow["group_id"], line.work.keys["x"], discard.FIELD, True, admin_user["user_id"]))
    line.work.finish("a", A)
    before = kept(line, "b")

    pull(line)

    assert order(line) == "r a pull x b" and kept(line, "b") == before


def test_the_stopped_card_tried_again_starts_from_the_pulled_source(client, project, flow, admin_user, git_remote):
    remote = git_remote("main")
    folder = rewinds.connected(project, flow, remote)
    documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    stopped = {"alias": "t", "node_type": "document", "doc_type": "T", "label": "Work",
               "assignee": flow_graph.human(admin_user)}
    keys = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), stopped],
                              [("r", "a"), ("a", "t")])["keys"]
    line = flow_source_line.Line(flow_graph_work.Work(flow, admin_user, keys),
                                 flow_graph_pull.Pulls(client, flow, folder, remote))
    line.work.start()
    line.work.finish("a", A)
    pull(line)
    pulled = rewinds.head(folder)
    assert order(line) == "r a pull t"

    body = {"request_id": "again-1", "expected_context": basis.view(flow, keys["t"])["context"]}
    again = recovery.retry(flow, admin_user["user_id"], keys["t"], body, lambda: None)["new_attempt_id"]

    workspace.prepare_attempt(again, project_id=flow["project_id"], group_id=flow["group_id"])
    assert workspace.attempt(again)["input_commit"] == pulled


def test_a_rewind_of_the_card_behind_the_pull_takes_back_its_work_before_and_after_it_only(begin, client):
    line = begin("r a b c", a=A)
    rewinds.chat_commit(line.folder, {"early.txt": "early\n"}, card=(line.work, "b"))
    pull(line)
    line.work.finish("b", B)
    assert line.texts() == {**A, **ONE, **B, "early.txt": "early\n"}

    assert rewinds.told(rewinds.ask(client, line.work, "b"))["operation_status"] == "completed"

    assert line.texts() == {**A, **ONE} and line.work.states()["pull"] == "done"


def test_a_rewind_that_meets_the_later_chat_work_asks_a_person_and_keeps_it(begin, client):
    line = begin("r a b c", a=A)
    rewinds.chat_commit(line.folder, {"same.txt": "first\n"}, card=(line.work, "b"))
    line.chat({"same.txt": "second\n"})
    line.work.finish("b", B)
    assert order(line) == "r a chat b c" and line.texts() == {**A, **B, "same.txt": "second\n"}

    assert rewinds.told(rewinds.ask(client, line.work, "b"))["operation_status"] == "conflict"
    rewinds.resolve(line.work.flow_id, {"same.txt": "second\n"})

    assert line.texts() == {**A, "same.txt": "second\n"}
    assert (line.work.states()["chat"], line.work.states()["b"]) == ("done", "pending")


# ── only the server may put a card there ──

def put_between(keys, record, *, condition=None, source="a", more=()):
    """The definition with ``n_new`` between ``a`` and the started card ``b``."""
    old = next(e for e in record["edges"] if e["target"] == keys["b"])
    new = {**next(n for n in record["nodes"] if n["node_key"] == keys["c"]), "node_key": "n_new"}
    edges = [e for e in record["edges"] if e is not old]
    edges += [{**old, "edge_id": "e_in", "source": keys[source], "target": "n_new"},
              {**old, "edge_id": "e_out", "source": "n_new", "condition": condition}]
    edges += [{"edge_id": f"e_more_{at}", "source": keys.get(start, start), "target": keys.get(end, end),
               "condition": None} for at, (start, end) in enumerate(more)]
    return [*record["nodes"], new], edges


@pytest.mark.parametrize("placed, change", [
    ((), {}), (("n_new",), {"condition": "approved"}), (("n_new",), {"source": "r"}),
    (("n_new",), {"more": [("r", "n_new")]}), (("n_new",), {"more": [("r", "b")]})],
    ids=["not-by-the-server", "condition", "other-source", "second-arrow-in", "second-arrow-into-the-card"])
def test_any_other_change_before_a_started_card_is_refused(flow, admin_user, placed, change):
    work = flow_graph_work.begin(flow, admin_user, ["r a b c"])
    work.finish("a")
    record = source_cards.revision(flow)
    editing.protect_definition(flow["group_id"], *put_between(work.keys, record), placed=frozenset({"n_new"}))

    with pytest.raises(GraphApiError) as refused:
        editing.protect_definition(flow["group_id"], *put_between(work.keys, record, **change),
                                   placed=frozenset(placed))

    assert (refused.value.code, refused.value.params["node_keys"]) == ("graph_node_protected", [work.keys["b"]])


def drawn_between(flow, user) -> tuple:
    """A run whose card ``b`` is started, and the save request with a new card between ``a`` and ``b``."""
    work = flow_graph_work.begin(flow, user, ["r a b c"])
    work.finish("a")
    body = flow_graph.canvas_request(flow)
    body["nodes"].append({"client_key": "tmp_new", "node_type": "custom", "label": "Between"})
    body["edges"] = [e for e in body["edges"] if e["target"] != work.keys["b"]] + [
        {"client_key": "tmp_in", "source": work.keys["a"], "target": "tmp_new"},
        {"client_key": "tmp_out", "source": "tmp_new", "target": work.keys["b"]}]
    return work, body


def test_a_person_who_draws_a_card_before_a_started_one_is_refused(client, flow, admin_user):
    _work, body = drawn_between(flow, admin_user)

    response = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)

    assert (response.status_code, response.json()["error"]["code"]) == (409, "graph_node_protected")


def test_the_save_of_a_chat_ai_with_a_card_before_a_started_one_is_refused(flow, admin_user):
    """The save the chat's placement makes (``chat.control.service.place``), given the shape only the server may make."""
    work, body = drawn_between(flow, admin_user)
    stored = flow_graph.canvas_request(flow)

    with editing.acting_as(editing.AI), pytest.raises(GraphApiError) as refused:
        with_flow_guard(flow["group_id"], lambda: graph_service.write_draft(
            flow, admin_user["user_id"], draft_request.parse_draft(body), None,
            registered_doc_types(flow["project_id"]), join_rule=True))

    assert (refused.value.code, refused.value.params["node_keys"]) == ("graph_node_protected", [work.keys["b"]])
    assert flow_graph.canvas_request(flow) == stored


@pytest.mark.parametrize("head, arrows", [("h", [("new", "h"), ("h", "z")]), ("gone", [("h", "z")])])
def test_a_card_in_front_of_the_line_is_joined_to_the_first_card_the_draft_still_has(head, arrows):
    nodes, edges = [{"node_key": "h"}, {"node_key": "z"}], [
        {"edge_id": "e1", "source": "h", "target": "z", "condition": None}]

    made = placement.splice(nodes, edges, placement.Place(None, None, head), {"node_key": "new"}, "e_in", "e_out",
                            known=[])

    assert [(e["source"], e["target"]) for e in made.edges] == arrows and {"node_key": "new"} in made.nodes
