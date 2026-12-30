"""Position fixtures for chat work cards."""
import pytest

from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.store import layout_store
from testkit.seed import documents, flow_graph_work, source_cards


@pytest.fixture
def stand(worktree_flow, admin_user):
    """``stand({key: (x, y)})``: a person put the cards there."""
    def go(at):
        for key, (x, y) in at.items():
            layout_store.save_position(worktree_flow["group_id"], key, x, y, admin_user["user_id"])

    return go


@pytest.fixture
def begin(worktree_flow, admin_user, stand):
    """``begin(main, at, *done, mode=)``: the run of the drawing with the cards ``at`` moved there and ``done`` finished."""
    def go(main, at, *done, mode=None):
        work = flow_graph_work.begin(worktree_flow, admin_user, main, mode=mode)
        for alias in done:
            work.finish(alias, {})
        stand({work.keys[alias]: spot for alias, spot in at.items()})
        return work

    return go


@pytest.fixture
def chat_work(talk, repo):
    """``chat_work(name)``: a chat commits the file ``name`` and ends."""
    return lambda name="chat.txt": talk(lambda: source_cards.commit(repo, name, f"{name}\n"))


@pytest.fixture
def papers(worktree_flow, admin_user, stand):
    """``papers(spots)``: a document no card holds at each of the places; ``{key: place}``."""
    def go(spots):
        at = {doc_key(documents.create_document(worktree_flow, admin_user)["doc_id"]): spot for spot in spots}
        stand(at)
        return at

    return go
