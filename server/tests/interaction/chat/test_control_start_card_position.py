"""A start card a chat places (requirement R or bug B) is saved at the Canvas origin, not on the auto-placed row."""
import os

import pytest

from flowgate.flow.graph.canvas.canvas import load_flow
from flowgate.flow.graph.store import definition_store, layout_store
from flowgate.interaction.chat.control import service


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a placement may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_placed_start_card_is_saved_at_the_origin(flow, admin_user, storage_root, doc_type):
    flow_id = flow["group_id"]

    result = service.place(load_flow(flow_id), admin_user["user_id"], {"cards": [{"doc_type": doc_type}]}, "ko")

    [card] = result["cards"]
    [node] = definition_store.draft(flow_id)["nodes"]
    assert node["node_key"] == card["node_key"] and node["doc_type"] == doc_type
    assert layout_store.positions(flow_id) == {card["node_key"]: (0.0, 0.0)}
