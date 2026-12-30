"""Where the card of a chat's work is drawn: on the next place after the card before it, stored with the card. The cards
behind it make room, done cards and what else is on the Canvas stay."""
import pytest

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.canvas.canvas import drawn_positions
from flowgate.flow.graph.engine import root_start
from flowgate.flow.graph.model import card_layout
from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.run.source_card import entry
from flowgate.flow.graph.store import layout_memory, layout_store
from testkit.seed import delivery_gate, documents, flow_graph, flow_graph_release, flow_graph_work, source_cards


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


def places(flow) -> dict:
    return drawn_positions(flow["group_id"], None)[None]


def named(work) -> dict:
    """``{alias: place}`` of the cards, the new one as ``chat``; every place is stored."""
    now, stored = places(work.flow), layout_store.positions(work.flow_id)
    names = {key: alias for alias, key in work.keys.items()}
    names |= {card["key"]: "chat" for card in source_cards.cards(work.flow)}
    assert {key: stored.get(key) for key in names} == {key: now[key] for key in names}
    return {alias: now[key] for key, alias in names.items()}


@pytest.mark.parametrize("main, at, expected", [
    ("r a", {}, (520, 0)),
    ("r a b c", {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (520, 160)}, (260, 160)),
    ("r a", {"r": (0, 0), "a": (0, 160)}, (0, 320)),
    ("r a", {"r": (0, 0), "a": (500, 300)}, (760, 300)),
], ids=["one line", "second line", "vertical", "the card before was moved"])
def test_the_card_is_drawn_right_after_the_card_before_it(begin, chat_work, main, at, expected):
    work = begin([main], at, *main.split()[1:])
    before = {alias: places(work.flow)[key] for alias, key in work.keys.items()}

    chat_work()

    assert named(work) == {**before, "chat": expected}


@pytest.mark.parametrize("mode, behind", [("step", "pending"), (None, "open")], ids=["waiting", "stopped"])
def test_the_cards_behind_it_go_one_place_on_and_nothing_is_learned_from_it(begin, chat_work, admin_user, mode, behind):
    work = begin(["r a b c"], {}, "a", mode=mode)
    undo = layout_memory.save_undo(work.flow_id, admin_user["user_id"], {})
    layout_memory.mark_placed(work.flow_id, admin_user["user_id"], {work.keys["b"]: (520, 0, work.keys["a"])})

    chat_work()

    assert flow_graph.node_states(work.run_id).get(work.keys["b"], "pending") == behind
    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "b": (780, 0), "c": (1040, 0)}
    assert layout_memory.placed_since(work.flow_id, undo) == {work.keys["b"]: (780, 0)}
    assert layout_memory.last_undo_id(work.flow_id) == undo and layout_memory.samples(admin_user["user_id"]) == []


@pytest.mark.parametrize("width", [800, 1060], ids=["three cards wide", "four cards wide"])
def test_the_cards_behind_it_keep_their_order_whatever_canvas_width_was_last_looked_at(
        begin, chat_work, admin_user, width):
    user_card_layout.upsert(admin_user["user_id"], "auto")
    layout_memory.save_width(admin_user["user_id"], width)
    work = begin(["r a b c"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (780, 0)}, "a")

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "b": (780, 0), "c": (780, 160)}


def test_a_card_of_another_line_and_a_document_are_passed_over(begin, chat_work, papers):
    work = begin(["r a b", "a x"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "x": (780, 0)}, "a")
    paper = papers([(1040, 0)])

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "x": (780, 0), "b": (1300, 0)}
    assert paper.items() <= places(work.flow).items()


@pytest.mark.parametrize("main, behind, moved", [
    ("r a", {}, {}), ("r a b", {"b": (520 + 260 * 60, 0)}, {"b": (520 + 260 * 61, 0)})],
    ids=["nothing behind", "a stopped card behind"])
def test_a_card_finds_a_place_behind_sixty_taken_ones_and_keeps_it(begin, chat_work, papers, main, behind, moved):
    work = begin([main], {"r": (0, 0), "a": (260, 0), **behind}, "a")
    taken = papers([(520 + 260 * at, 0) for at in range(60)])

    chat_work()

    drawn, [card] = places(work.flow), source_cards.cards(work.flow)
    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520 + 260 * 60, 0), **moved}
    assert taken.items() <= drawn.items() and not card_layout.overlapped(drawn, [card["key"]])
    states = flow_graph.node_states(work.run_id)
    assert (states[work.keys["a"]], card["status"], source_cards.unfinished(work.flow)) == ("done", "done", 0)

    source_cards.make_again(work.flow)

    assert places(work.flow) == drawn and source_cards.cards(work.flow) == [card]
    assert flow_graph.node_states(work.run_id) == states and source_cards.unfinished(work.flow) == 0


def test_the_first_card_of_a_line_goes_behind_what_is_in_its_way_when_a_card_comes_in_front(
        chat_work, worktree_flow, client, papers):
    chat_work("a.txt")
    [first] = source_cards.cards(worktree_flow)
    run_id = client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current").json()["run"]["run_id"]
    flow_graph_release.set_status(run_id, first["key"], "pending")      # the card as a rewind leaves it
    taken = papers([(520 + 260 * at, 0) for at in range(60)])

    chat_work("b.txt")

    new = next(card["key"] for card in source_cards.cards(worktree_flow) if card["key"] != first["key"])
    assert places(worktree_flow) == {**taken, new: (260, 0), first["key"]: (520 + 260 * 60, 0)}


def test_the_place_stays_when_more_work_is_gathered_or_the_end_is_told_again(chat_work, worktree_flow, worktree_chat,
                                                                             admin_user, stand):
    start, run = chat_work("a.txt")
    [card] = source_cards.cards(worktree_flow)
    assert places(worktree_flow) == {card["key"]: (260, 0)}
    stand({card["key"]: (700, 500)})

    entry.chat_ended(worktree_flow["group_id"], run.run_id, doc_id=worktree_chat["doc_id"], start_head=start,
                     user_id=admin_user["user_id"])
    chat_work("b.txt")

    assert source_cards.cards(worktree_flow) == [card] and places(worktree_flow) == {card["key"]: (700, 500)}


@pytest.mark.parametrize("preference, card_at, document_at, expected", [
    (None, (260, 0), None, (0, 0)), ("vertical", (0, 160), None, (0, 0)), (None, (260, 0), (0, 320), (0, 320)),
    (None, (260, 0), (300, 50), (0, 0)), (None, (0, 0), None, (0, 160))],
    ids=["one step before", "vertical", "where its document stood", "its document stood on a card", "no room before"])
def test_a_start_card_that_comes_later_is_drawn_beside_the_done_card(
        chat_work, worktree_flow, admin_user, stand, preference, card_at, document_at, expected):
    if preference:
        user_card_layout.upsert(admin_user["user_id"], preference)
    chat_work()
    [card] = source_cards.cards(worktree_flow)
    if card_at == (0, 0):
        stand({card["key"]: card_at})                                   # a card made before places were stored
    root = delivery_gate.root_document(worktree_flow, admin_user)
    if document_at:
        stand({doc_key(root["doc_id"]): document_at})

    key = root_start.ensure_in_guard(worktree_flow["group_id"])

    assert places(worktree_flow) == {key: expected, card["key"]: card_at}



