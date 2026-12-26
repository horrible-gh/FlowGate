"""A chat placing cards into and around a subflow: the placement call, where the cards are drawn and the undo of a tidy."""
import pytest

from flowgate.flow.graph.store import layout_store


LAYOUT = {"direction": "horizontal"}


# words of the first message of the chat (``live_chat``); the spaces between them do not count
AS_ASKED = {**LAYOUT, "tidy": False, "user_words": "look at  the repository"}


@pytest.fixture
def place(worker_client, flow_id):
    """``place(status, **body)`` -> the chat's placement answer, or its error."""
    def go(status=201, **body):
        response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"layout": LAYOUT, **body})
        assert response.status_code == status, response.text
        return response.json() if status == 201 else response.json()["error"]

    return go


def named(keys, answer, *names):
    """``keys`` with the placed cards under ``names``."""
    return {**keys, **dict(zip(names, (card["node_key"] for card in answer["cards"])))}


def places(client, flow_id, subflow_key):
    """``{node_key: (x, y)}`` of both canvases as a person sees them."""
    out = {}
    for params in ({}, {"subflow": subflow_key}):
        response = client.get(f"/api/v1/flows/{flow_id}/canvas", params={"view": "draft", **params})
        assert response.status_code == 200, response.text
        out |= {n["node_key"]: (n["position"]["x"], n["position"]["y"]) for n in response.json()["nodes"]}
    return out


def in_a_row(at, *keys):
    """Whether the cards stand on one line, each the same step to the right of the one before."""
    x, y = at[keys[0]]
    return [at[key] for key in keys] == [(x + 260 * i, y) for i in range(len(keys))]


@pytest.fixture
def put(flow_id, admin_user):
    """``put(keys, r=(0, 0))``: the cards are drawn there, as after a person moved them."""
    def go(keys, **at):
        for alias, (x, y) in at.items():
            layout_store.save_position(flow_id, keys[alias], x, y, admin_user["user_id"])

    return go


@pytest.fixture
def undo(place, ask_undo):
    """``undo(answer)``, asked by the user, puts back the tidy of a placement: ``(restored, moved)`` as ``{node_key: (x, y)}``. ``undo_id``:
    an earlier tidy than the last one."""
    def go(answer, undo_id=None):
        layout = place(cards=[], layout=ask_undo(undo_id or answer["layout"]["undo_id"]))["layout"]
        return tuple({key: (at["x"], at["y"]) for key, at in layout[name].items()} for name in ("restored", "moved"))

    return go


def placed_keys(answer):
    return [card["node_key"] for card in answer["cards"]]
