"""A test card a chat placed on its Flow."""
import pytest


@pytest.fixture
def laid(worker_client, flow_id, root_doc):
    """The answer of the chat placing one test card (``T``, "Build report") with the layout it chose."""
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "cards": [{"label": "Build report", "doc_type": "T"}], "layout": {"preference": "horizontal"}})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def laid_key(laid):
    return laid["cards"][0]["node_key"]
