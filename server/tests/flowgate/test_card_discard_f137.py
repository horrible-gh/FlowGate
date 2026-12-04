"""F137: card discard — a discarded card is never opened and never waited for (resolver, completion, idle
reason), its reason is optional text, and the chat transport takes only ``reason``."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from flowgate.flow.graph.model import frontier
from flowgate.flow.graph.model.frontier import NodeRun, RunState
from flowgate.flow.graph.model.graph_model import Graph, GraphEdge, GraphNode
from flowgate.flow.graph.policies import completion
from flowgate.flow.graph.run import discard


def _graph(keys, edges):
    nodes = tuple(GraphNode(k, "document", "T", k) for k in keys)
    return Graph(nodes, tuple(GraphEdge(f"e{i}", s, t) for i, (s, t) in enumerate(edges)))


@pytest.fixture
def scope(monkeypatch):
    def install(graph):
        targets = frozenset(graph.node_keys())
        stub = lambda _g: SimpleNamespace(targets=targets)          # noqa: E731
        monkeypatch.setattr(frontier, "run_scope", stub)
        monkeypatch.setattr(completion, "run_scope", stub)
    return install


def _state(statuses, discarded=(), held=()):
    gone = frozenset(discarded)
    return RunState("running", {k: NodeRun(k, s) for k, s in statuses.items()},
                    held=frozenset(held) | gone, discarded=gone)


def test_a_discarded_predecessor_does_not_hold_back_the_card_below(scope):
    g = _graph(["A", "B"], [("A", "B")])
    scope(g)
    assert frontier.run_candidates(g, _state({"A": "pending", "B": "pending"})) == ["A"]
    assert frontier.run_candidates(g, _state({"A": "pending", "B": "pending"}, discarded={"A"})) == ["B"]


def test_a_discarded_card_in_review_is_not_waited_for_and_never_reopened(scope):
    g = _graph(["A", "B"], [("A", "B")])
    scope(g)
    s = _state({"A": "review", "B": "pending"}, discarded={"A"})
    assert frontier.run_candidates(g, s) == ["B"]
    assert frontier.openable_only(_state({"A": "pending"}, discarded={"A"}), ["A"]) == []


def test_a_join_opens_once_its_live_predecessor_is_done_and_the_other_is_discarded(scope):
    g = _graph(["A", "B", "C"], [("A", "C"), ("B", "C")])
    scope(g)
    s = _state({"A": "done", "B": "open", "C": "pending"}, discarded={"B"})
    assert {e["source"]: e["state"] for e in frontier.in_edge_states(g, s, "C")} == {"A": "completed", "B": "completed"}
    assert frontier.run_candidates(g, s) == ["C"]
    kept = _state({"A": "done", "B": "open", "C": "pending"})
    assert frontier.run_candidates(g, kept) == []


def test_the_virtual_state_keeps_the_discarded_cards(scope):
    s = _state({"A": "pending"}, discarded={"A"})
    assert frontier.virtual(s, frontier.Decision()).discarded == frozenset({"A"})
    assert s.finished("A") and not _state({"A": "review"}).finished("A")


def test_a_discarded_target_counts_as_finished_for_completion(scope):
    g = _graph(["A", "B"], [("A", "B")])
    scope(g)
    policy = completion.ALL_DONE
    assert not policy.is_complete(g, _state({"A": "review", "B": "done"}))
    assert policy.is_complete(g, _state({"A": "review", "B": "done"}, discarded={"A"}))
    assert not policy.is_complete(g, _state({"A": "pending", "B": "pending"}, discarded={"A"}))
    # an older state object without ``discarded`` is judged as before
    legacy = SimpleNamespace(has_active_attempts=False, node=lambda k: NodeRun(k, "done"))
    assert policy.is_complete(g, legacy)


@pytest.mark.parametrize("raw,stored", [(None, None), ("", None), ("   ", None), (" 필요 없음 ", "필요 없음"),
                                        ("x" * 600, "x" * discard.REASON_MAX)])
def test_the_reason_is_optional_trimmed_text(raw, stored):
    assert discard.clean_reason(raw) == stored


def test_a_reason_that_is_not_text_is_refused():
    with pytest.raises(ValueError):
        discard.clean_reason(3)


def test_not_openable_is_held_and_discarded(monkeypatch):
    monkeypatch.setattr(discard.hold, "held", lambda _f: frozenset({"H"}))
    monkeypatch.setattr(discard, "discarded", lambda _f: frozenset({"D"}))
    assert discard.not_openable("f") == frozenset({"H", "D"})


def test_a_done_card_cannot_be_discarded_and_a_stopping_run_refuses(monkeypatch):
    import flowgate.flow.graph.time_machine.operation as operation
    monkeypatch.setattr(operation, "require_no_operation", lambda _f: None)
    run = {"run_id": "r", "status": "idle"}
    monkeypatch.setattr(discard.engine, "active_run", lambda _f: run)
    monkeypatch.setattr(discard.engine, "node_runs", lambda _r: [{"node_key": "A", "status": "done"},
                                                                 {"node_key": "B", "status": "review"}])
    with pytest.raises(discard.engine.GraphApiError) as refused:
        discard.require_changeable("f", "A", True)
    assert refused.value.code == discard.DONE_NODE
    assert discard.require_changeable("f", "A", False) is run          # a cancel is never refused for done
    assert discard.require_changeable("f", "B", True) is run           # review: allowed
    run["status"] = "stopping"
    with pytest.raises(discard.engine.GraphApiError) as locked:
        discard.require_changeable("f", "B", True)
    assert locked.value.code == "graph_run_locked"


def test_the_chat_transport_takes_only_a_reason(monkeypatch):
    from flowgate.interaction.chat.control import discard_tools
    from flowgate.flow.graph.engine.errors import GraphApiError
    calls = []
    monkeypatch.setattr(discard_tools, "_writer", lambda _c: None)
    monkeypatch.setattr(discard, "write", lambda group, key, on, reason, user: calls.append((key, on, reason)) or {"ok": 1})
    caller = SimpleNamespace(group={"group_id": "f"}, scope=SimpleNamespace(user_id="u", project_id="p"))
    assert discard_tools.change(caller, "A", True, {"reason": "중복"}) == {"ok": 1}
    assert discard_tools.change(caller, "A", False, None) == {"ok": 1}
    assert calls == [("A", True, "중복"), ("A", False, None)]
    with pytest.raises(GraphApiError):
        discard_tools.change(caller, "A", True, {"why": "x"})
    with pytest.raises(GraphApiError):
        discard_tools.change(caller, "A", False, {"reason": "x"})


def _chat_caller(mode):
    return SimpleNamespace(group={"group_id": "f"}, scope=SimpleNamespace(user_id="u", project_id="p", chat_mode=mode))


def test_the_chat_refuses_a_user_without_write_permission(monkeypatch):
    from flowgate.interaction.chat.control import discard_tools
    from flowgate.flow.graph.engine.errors import GraphApiError
    monkeypatch.setattr(discard_tools.authz, "has_permission", lambda *_a: False)
    with pytest.raises(GraphApiError) as refused:
        discard_tools.change(_chat_caller("edit"), "A", True, None)
    assert refused.value.status == 403 and refused.value.code == "flow_write_forbidden"


@pytest.mark.parametrize("mode", ["read_only", None])
@pytest.mark.parametrize("on", [True, False])
def test_a_reading_mode_chat_is_refused_and_the_card_stays(monkeypatch, mode, on):
    """Reading mode never discards or takes a discard back, even with the Flow's write permission."""
    from flowgate.interaction.chat.control import discard_tools
    from flowgate.flow.graph.engine.errors import GraphApiError
    calls = []
    monkeypatch.setattr(discard_tools.authz, "has_permission", lambda *_a: True)
    monkeypatch.setattr(discard, "write", lambda *a: calls.append(a) or {"ok": 1})
    with pytest.raises(GraphApiError) as refused:
        discard_tools.change(_chat_caller(mode), "A", on, None)
    assert refused.value.status == 403 and refused.value.code == "chat_read_mode_forbidden"
    assert refused.value.params == {"flow_id": "f", "chat_mode": "read_only"}
    assert calls == []


@pytest.mark.parametrize("mode", ["execute", "edit", "edit_once"])
def test_execute_and_edit_chats_may_discard(monkeypatch, mode):
    from flowgate.interaction.chat.control import discard_tools
    calls = []
    monkeypatch.setattr(discard_tools.authz, "has_permission", lambda *_a: True)
    monkeypatch.setattr(discard, "write", lambda group, key, on, reason, user: calls.append((key, on)) or {"ok": 1})
    assert discard_tools.change(_chat_caller(mode), "A", True, None) == {"ok": 1}
    assert discard_tools.change(_chat_caller(mode), "A", False, None) == {"ok": 1}
    assert calls == [("A", True), ("A", False)]


@pytest.mark.parametrize("method", ["post", "delete"])
def test_the_cli_route_refuses_a_reading_mode_chat(monkeypatch, method):
    """POST / DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}/discard: 403, and nothing is written."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from flowgate.interaction.chat.control import authz, routes
    calls = []
    monkeypatch.setattr(authz, "caller_from_bearer", lambda raw, flow_id, write: _chat_caller("read_only"))
    monkeypatch.setattr(authz, "has_permission", lambda *_a: True)
    monkeypatch.setattr(discard, "write", lambda *a: calls.append(a) or {"ok": 1})
    app = FastAPI()
    app.include_router(routes.router)
    res = getattr(TestClient(app), method)("/api/v2/chat/flows/f/nodes/A/discard",
                                           headers={"Authorization": "Bearer t"})
    assert res.status_code == 403 and res.json()["error"]["code"] == "chat_read_mode_forbidden"
    assert calls == []


def test_the_api_tool_refuses_a_reading_mode_chat(monkeypatch):
    from flowgate.interaction.chat.control import authz, discard_tools
    calls = []
    monkeypatch.setattr(authz, "caller_from_run", lambda run, flow_id, write: _chat_caller("read_only"))
    monkeypatch.setattr(authz, "has_permission", lambda *_a: True)
    monkeypatch.setattr(discard, "write", lambda *a: calls.append(a) or {"ok": 1})
    result = discard_tools.discard_call({"group_id": "f"}, {"node_key": "A"})
    assert "chat_read_mode_forbidden" in str(result)
    assert calls == []


def test_both_chat_tools_are_offered():
    from flowgate.interaction.chat.control import tools
    names = {d["name"] for d in tools.descriptors()}
    assert {"discard_flow_card", "cancel_flow_card_discard"} <= names


@pytest.mark.parametrize("access,offered", [(None, False), ("execute", True), ("edit", True)])
def test_a_reading_mode_chat_run_is_not_offered_the_discard_tools(access, offered):
    from flowgate.interaction.chat.session import integration
    run = {"run_id": "r", "chat_command_access": access, "chat_command_capability": access is not None}
    names = {d["name"] for d in integration.provide_chat_tools(run)}
    pair = {"discard_flow_card", "cancel_flow_card_discard"}
    assert (pair <= names) if offered else not (names & pair)


def test_every_discard_route_is_classified_in_the_access_inventory():
    """The server refuses to start while any route is missing from the access inventory (annotate_access_routes)."""
    from flowgate.account.identity.auth.access_boundary import INVENTORY
    from flowgate.flow.card.settings.routes import router as card_router
    from flowgate.interaction.chat.control.routes import router as chat_router
    keys = {f"{m} {r.path}" for router in (card_router, chat_router) for r in router.routes
            if r.path.endswith("/discard") for m in r.methods}
    assert keys == {
        "POST /api/v1/flows/{flow_id}/nodes/{node_key}/discard",
        "DELETE /api/v1/flows/{flow_id}/nodes/{node_key}/discard",
        "POST /api/v2/chat/flows/{flow_id}/nodes/{node_key}/discard",
        "DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}/discard",
    }
    assert {key: INVENTORY.get(key) for key in keys} == dict.fromkeys(keys, "project:project.document.read")
