"""Read the drawn and stored positions of cards for chat work tests."""
from flowgate.flow.graph.canvas.canvas import drawn_positions
from flowgate.flow.graph.store import layout_store
from testkit.seed import source_cards


def places(flow) -> dict:
    return drawn_positions(flow["group_id"], None)[None]


def named(work) -> dict:
    """``{alias: place}`` of the cards, the new one as ``chat``; every place is stored."""
    now, stored = places(work.flow), layout_store.positions(work.flow_id)
    names = {key: alias for alias, key in work.keys.items()}
    names |= {card["key"]: "chat" for card in source_cards.cards(work.flow)}
    assert {key: stored.get(key) for key in names} == {key: now[key] for key in names}
    return {alias: now[key] for key, alias in names.items()}
