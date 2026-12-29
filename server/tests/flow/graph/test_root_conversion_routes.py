"""The start card of a confirmed Flow changes kind (R <-> B): the Flow goes on with the new root document, the old one
stays as history, no definition changes, and work going on in the Flow refuses the change."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from flowgate.flow.graph.store import assignment_store, definition_store, run_store
from flowgate.infra.db.connection import get_store
from testkit import seed, wait
from testkit.fakes.ai_invoke import worktree_prepare_hold  # noqa: F401  (fixture)
from testkit.fakes.flow_graph import before_conversion_guard, fail_root_binding_move  # noqa: F401  (fixtures)
from testkit.seed import delivery_gate, delivery_verify, flow_card, flow_graph
from testkit.seed import flow_graph_release as states
from testkit.seed.flow_graph_work import Work

START = "/api/v1/ai-invoke/start"
TABLES = ("documents", "attachments", "id_counter", "workflow_events", "graph_node_documents", "graph_root_bindings",
          "graph_node_runs", "graph_draft_nodes")


def convert(client, doc_id, new_type="B", **headers):
    return client.patch(f"/api/v1/documents/{doc_id}/root-type", json={"new_type": new_type}, headers=headers)


def converted(client, doc_id, new_type="B"):
    response = convert(client, doc_id, new_type)
    assert response.status_code == 200, response.text
    return response.json()["data"]["doc_id"]


def refusal_told(client, doc_id):
    """The refusal code the document read tells before anybody asks for the change."""
    read = client.get(f"/api/v1/documents/{doc_id}", params={"include": "root_conversion"}).json()
    return (read["root_conversion"]["refusal"] or {}).get("code")


def bound(flow):
    binding = assignment_store.root_binding(flow["group_id"])
    return binding["doc_id"], binding["doc_type"]


def everything(storage_root):
    """The rows a conversion writes and every stored file."""
    rows = {table: sorted(map(repr, map(dict, get_store()._fetch_all(f"SELECT * FROM {table}")))) for table in TABLES}
    files = {path.relative_to(storage_root): path.read_bytes() for path in storage_root.rglob("*") if path.is_file()}
    return rows, files


@pytest.fixture
def confirmed(flow, admin_user):
    """``confirmed(kind="R")``: ``root -> a -> b`` confirmed with a filed root document no other document points at.
    Returns ``{"root", "keys"}``."""
    def make(kind="R"):
        root = flow_card.standalone_document(flow, admin_user, title="Start", type_code=kind)
        nodes = [flow_graph.root("r", doc_type=kind), flow_graph.card("a"), flow_graph.card("b")]
        keys = flow_graph.confirm(flow, admin_user, nodes, [("r", "a"), ("a", "b")])["keys"]
        return {"root": root["doc_id"], "keys": keys}
    return make


@pytest.fixture
def resting(flow, admin_user, confirmed):
    """``confirmed()`` whose run rests with the root and ``a`` done; ``run_id`` is added."""
    made = confirmed()
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [made["keys"]["r"], made["keys"]["a"]])
    return {**made, "run_id": run_id}


def test_a_flow_converted_before_its_first_run_starts_with_the_new_root(client, flow, admin_user, confirmed):
    made = confirmed()
    assert refusal_told(client, made["root"]) is None

    response = convert(client, made["root"])

    assert response.status_code == 200, response.text
    new, told = response.json()["data"]["doc_id"], response.json()["conversion"]
    assert (told["mode"], told["child_count"], told["draft_node_keys"]) == ("succession", 0, [])
    assert flow_card.document(made["root"])["superseded_by"] == new and flow_card.body_text(made["root"])
    assert bound(flow) == (new, "R")
    row = flow_graph.node_row(flow_graph.start(flow, admin_user)["run_id"], made["keys"]["r"])
    assert (row["status"], row["result_doc_id"], row["root_bound"]) == ("done", new, 1)


def test_a_run_with_a_card_done_goes_on_as_the_same_run(client, flow, admin_user, confirmed):
    made = confirmed()
    work = Work(flow, admin_user, made["keys"])
    run_id = work.start()["run_id"]
    report = work.finish("a")
    before = flow_graph.node_row(run_id, made["keys"]["a"]), flow_card.document(report)

    new = converted(client, made["root"])

    assert flow_graph.node_row(run_id, made["keys"]["r"])["result_doc_id"] == new
    assert (flow_graph.node_row(run_id, made["keys"]["a"]), flow_card.document(report)) == before
    assert work.told("open") == {"b"}
    work.finish("b")
    assert run_store.current_run(flow["group_id"])["run_id"] == run_id
    assert work.told("done") == {"r", "a", "b"}


@pytest.mark.parametrize("kind, other", [("R", "B"), ("B", "R")])
def test_a_flow_with_a_draft_is_confirmed_again_and_its_start_card_keeps_its_kind(client, flow, admin_user, confirmed,
                                                                                  kind, other):
    made = confirmed(kind)
    r, a = made["keys"]["r"], made["keys"]["a"]
    nodes = [flow_graph.kept(flow_graph.root("r", doc_type=kind), r), flow_graph.kept(flow_graph.card("a"), a)]
    flow_graph.save_draft(flow, admin_user, [*nodes, flow_graph.card("c")], [(r, a), (a, "c")])
    draft = definition_store.draft(flow["group_id"])

    new = converted(client, made["root"], other)

    assert definition_store.draft(flow["group_id"]) == draft
    again = flow_graph.confirm_stored(flow, admin_user)
    stored = definition_store.revision(flow["group_id"], again["revision_no"])["nodes"]
    assert next(node for node in stored if node["node_key"] == r)["doc_type"] == kind
    assert bound(flow) == (new, kind) and flow_card.root_documents(flow) == [new]


def test_a_root_converted_there_and_back_is_a_requirement_again(client, flow, resting):
    bug = converted(client, resting["root"], "B")
    back = converted(client, bug, "R")

    assert flow_card.root_documents(flow) == [back] and flow_card.document(back)["type_code"] == "R"
    assert back != resting["root"] and flow_card.document(bug)["superseded_by"] == back
    assert bound(flow) == (back, "R")
    assert flow_graph.node_row(resting["run_id"], resting["keys"]["r"])["result_doc_id"] == back


def test_the_new_root_names_the_earlier_ones_whose_answers_stay_readable(client, resting, admin_user):
    def predecessors(doc_id):
        return client.get(f"/api/v1/documents/{doc_id}").json()["converted_predecessors"]

    first = resting["root"]
    item = flow_card.question(first, admin_user)
    answered = client.post(f"/api/v1/q/{first}/items/{item}/answers", json={"body": "Port 9090."})
    assert answered.status_code in (200, 201), answered.text
    assert predecessors(first) == []

    bug = converted(client, first, "B")
    back = converted(client, bug, "R")

    assert (predecessors(back), predecessors(bug), predecessors(first)) == ([bug, first], [first], [])
    kept = client.get(f"/api/v1/q/{first}").json()["qa"]["items"]
    assert [(row["id"], [answer["body"] for answer in row["answers"]]) for row in kept] == [(item, ["Port 9090."])]


def test_a_root_document_beside_the_start_card_is_refused_and_told_before(client, flow, admin_user, storage_root,
                                                                          resting):
    other = flow_card.standalone_document(flow, admin_user, title="Another", type_code="R")["doc_id"]
    before = everything(storage_root)

    told, response = refusal_told(client, other), convert(client, other)

    assert told == "root_not_start_card" and refusal_told(client, resting["root"]) is None
    assert (response.status_code, response.json()["error"]) == (409, told) and response.json()["detail"]
    assert everything(storage_root) == before


def test_a_start_card_added_after_the_first_confirmation_changes_kind(client, flow, admin_user):
    a = flow_graph.confirm(flow, admin_user, [flow_graph.card("a")])["keys"]["a"]
    r = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.kept(flow_graph.card("a"), a)],
                           [("r", a)])["keys"]["r"]
    start = {"node_key": r, **flow_graph.root("r")}
    assert assignment_store.root_binding(flow["group_id"]) is None

    new = converted(client, flow_card.line_document(flow, start, "requirement")["doc_id"])

    assert flow_card.line_document(flow, start, "requirement")["doc_id"] == new
    assert flow_card.root_documents(flow) == [new]


@pytest.mark.parametrize("kinds", [["R"], ["B", "R"], [None]], ids=["kept", "retyped-and-back", "removed"])
def test_a_draft_saved_after_the_change_leaves_the_bound_document_on_the_start_card(client, flow, admin_user,
                                                                                    confirmed, kinds):
    made = confirmed()
    r, a = made["keys"]["r"], made["keys"]["a"]
    flow_card.standalone_document(flow, admin_user, title="Another", type_code="R")      # a root on no card
    new = converted(client, made["root"])

    for kind in kinds:
        start = [flow_graph.kept(flow_graph.root("r", doc_type=kind), r)] if kind else []
        flow_graph.save_draft(flow, admin_user, [*start, flow_graph.kept(flow_graph.card("a"), a), flow_graph.card("c")],
                              [(r, a), (a, "c")] if start else [(a, "c")])

    held = [(row["doc_type"], row["doc_id"]) for row in flow_card.stored_lines(flow) if row["node_key"] == r]
    shown = flow_card.line_document(flow, {"node_key": r, **flow_graph.root("r")}, "requirement")
    assert held == [("B", new)] and shown["doc_id"] == new and bound(flow) == (new, "R")


@pytest.mark.parametrize("code", ["flow_ai_running", "flow_test_running", "flow_merging", "flow_question_open"])
def test_work_going_on_refuses_the_change_and_is_told_before(client, flow, admin_user, storage_root, resting, code):
    {"flow_ai_running": lambda: states.held(resting["run_id"], "running"),
     "flow_test_running": lambda: delivery_verify.make_run(delivery_verify.create_ts(flow, admin_user)),
     "flow_merging": lambda: delivery_gate.merge_session(flow),
     "flow_question_open": lambda: flow_card.question(resting["root"], admin_user)}[code]()
    before = everything(storage_root)

    told, response = refusal_told(client, resting["root"]), convert(client, resting["root"])

    assert told == code
    assert (response.status_code, response.json()["error"]) == (409, code) and response.json()["detail"]
    assert everything(storage_root) == before


def test_a_failure_while_the_binding_moves_takes_everything_back(client, flow, storage_root, resting,
                                                                 fail_root_binding_move):  # noqa: F811
    uploaded = client.post(f"/api/v1/documents/{resting['root']}/attachments",
                           files=[("file", ("notes.txt", b"hello\n", "text/plain"))])
    assert uploaded.status_code == 201, uploaded.text
    bug = converted(client, resting["root"])               # the way back needs a new number, reserved in the guard
    before = everything(storage_root)
    fail_root_binding_move()

    failed = convert(client, bug, "R")

    assert failed.status_code == 409, failed.text
    assert everything(storage_root) == before
    again = converted(client, bug, "R")
    assert bound(flow) == (again, "R")


def test_the_other_tabs_are_told_once_with_the_id_of_the_asking_one(client, flow, admin_user, confirmed, event_sink):
    made = confirmed()
    event_sink.subscribe(admin_user["user_id"], flow["project_id"])

    assert convert(client, made["root"], **{"x-canvas-client-id": "tab_1"}).status_code == 200

    def told():
        return [event.payload for event in event_sink.drain() if event.event_type == "graph_canvas_changed"]

    wait.until(told, timeout=5, message="no Canvas event")
    assert [(p["flow_id"], p["reason"], p["origin_client_id"]) for p in told()] == [
        (flow["group_id"], "documents", "tab_1")]


def test_a_run_started_while_the_change_waits_for_its_guard_wins(client, flow, admin_user, confirmed,
                                                                 before_conversion_guard):  # noqa: F811
    flow_graph.assign_ai_roles(admin_user, seed.providers.register_provider())
    made = confirmed()
    before_conversion_guard(lambda: flow_graph.start(flow, admin_user))

    response = convert(client, made["root"])

    assert (response.status_code, response.json()["error"]) == (409, "flow_ai_running")
    assert flow_card.document(made["root"])["superseded_by"] is None and bound(flow) == (made["root"], "R")
    assert run_store.current_run(flow["group_id"])["status"] == "running"


def test_an_ai_start_that_read_the_old_root_loses_to_the_change(client, flow, confirmed,
                                                                worktree_prepare_hold):  # noqa: F811
    made, provider = confirmed(), seed.providers.register_provider()
    _, module, number = flow["group_id"].split(".")
    request = {"project": flow["project_id"], "module": module, "group": number, "doc_ref": made["root"],
               "action_scope": "edit", "mode": "single", "provider_id": provider["id"]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, START, json=request)
        try:
            wait.until(worktree_prepare_hold.reached.is_set, timeout=10, message="the start never read the root")
            new = converted(client, made["root"])
        finally:
            worktree_prepare_hold.release.set()
        started = pending.result(timeout=20)

    assert (started.status_code, started.json()["code"]) == (409, "root_superseded"), started.text
    assert started.json()["live_root_doc_id"] == new and bound(flow) == (new, "R")
