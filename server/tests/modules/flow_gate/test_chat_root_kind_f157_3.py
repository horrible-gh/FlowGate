"""F157-3: the chat's start card kind conversion (``kind_tools``) runs the Inspector badge's own conversion.

Against the real documents store of the 0048 suite (SQLite with every migration, seeded Flows):

- an edit / execute chat converts an unassigned Flow's root R → B and back; the body file follows, the old id goes;
- a confirmed (Graph) Flow is refused with ``flow_owned_by_graph`` and nothing moves;
- an edit chat that holds the group's AI lease converts while it runs (its run is the lease owner); a chat whose run
  does not hold the lease is refused by the lease (423 ``GROUP_AI_RUN_LOCKED``), as the badge is.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.modules.flow_gate.test_root_type_conversion_graph_0048 import (  # noqa: F401 — env is a fixture
    FG,
    FU,
    USER,
    doc_row,
    env,
    rel_path,
    root,
)


def caller(flow, mode="edit", token=None):
    return SimpleNamespace(scope=SimpleNamespace(user_id=USER, project_id="flowgate", chat_mode=mode),
                           group={"group_id": flow, "project_id": "flowgate"}, token=token or {}, run=None)


@pytest.fixture()
def writable(monkeypatch):
    from flowgate.interaction.chat.control import authz
    monkeypatch.setattr(authz, "has_permission", lambda *a, **k: True)


def test_a_chat_converts_the_start_document_like_the_badge(env, writable):
    from flowgate.interaction.chat.control import kind_tools

    out = kind_tools.change(caller(FU), {"new_type": "B", "doc_id": root(FU)})
    assert (out["changed"], out["doc_id"], out["doc_type"], out["old_doc_id"]) == (True, root(FU, "B"), "B", root(FU))
    assert out["conversion"]["old_type"] == "R" and out["conversion"]["new_type"] == "B"
    assert root(FU, "B") in out["next"]
    assert doc_row(env, root(FU)) is None and doc_row(env, root(FU, "B"))["type_code"] == "B"
    assert "body preserved" in (env["storage"] / rel_path(FU, "B")).read_text(encoding="utf-8")

    same = kind_tools.change(caller(FU, "execute"), {"new_type": "B", "doc_id": root(FU, "B")})
    assert (same["changed"], same["doc_id"]) == (False, root(FU, "B"))

    back = kind_tools.change(caller(FU, "edit_once"), {"new_type": "R"})      # default: the Flow's one root
    assert (back["changed"], back["doc_id"], back["doc_type"]) == (True, root(FU), "R")
    assert "body preserved" in (env["storage"] / rel_path(FU)).read_text(encoding="utf-8")


def test_a_confirmed_flow_is_refused_with_its_own_code(env, writable):
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.flow.graph.engine.errors import GraphApiError

    before = doc_row(env, root(FG))
    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller(FG), {"new_type": "B", "doc_id": root(FG)})
    assert (caught.value.status, caught.value.code) == (409, "flow_owned_by_graph")
    assert caught.value.params["doc_id"] == root(FG) and caught.value.params["group_id"] == FG
    assert doc_row(env, root(FG)) == before and doc_row(env, root(FG, "B")) is None


def test_a_document_of_another_flow_is_not_found(env, writable):
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.flow.graph.engine.errors import GraphApiError

    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller(FU), {"new_type": "B", "doc_id": root(FG)})
    assert (caught.value.status, caught.value.code) == (404, "document_not_found")
    assert doc_row(env, root(FG))["type_code"] == "R"


def test_the_group_lease_owner_converts_and_another_run_is_refused(env, writable, monkeypatch):
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.flow.graph.ports import graph_execution_hooks
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.flow.graph.engine.errors import GraphApiError

    lease = {"group_id": FU, "run_id": "air_chat1", "token_id": "tok_chat1", "action_scope": "chat"}
    monkeypatch.setattr(group_ai_leases, "get_active", lambda gid: dict(lease) if gid == FU else None)
    monkeypatch.setattr(group_ai_leases, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(graph_execution_hooks, "call", lambda *a, **k: None)

    other = caller(FU, token={"token_id": "tok_other", "ai_run_id": "air_other"})
    assert kind_tools.lease_principal(other) is None
    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(other, {"new_type": "B", "doc_id": root(FU)})
    assert (caught.value.status, caught.value.code) == (423, "GROUP_AI_RUN_LOCKED")
    assert doc_row(env, root(FU))["type_code"] == "R"

    mine = caller(FU, token={"token_id": "tok_chat1", "ai_run_id": "air_chat1", "doc_ref": FU + ".0002-CH"})
    principal = kind_tools.lease_principal(mine)
    assert (principal.kind, principal.run_id, principal.token_id, principal.action_scope) == (
        "worker", "air_chat1", "tok_chat1", "chat")
    out = kind_tools.change(mine, {"new_type": "B", "doc_id": root(FU)})
    assert out["changed"] and doc_row(env, root(FU, "B"))["type_code"] == "B"
