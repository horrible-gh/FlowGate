"""Source-card insertion and ordering checks shared by the order tests."""
from testkit.seed import flow_graph, flow_graph_rewind as rewinds, source_cards

A, B, ONE, TWO = ({f"{name}.txt": f"{name}\n"} for name in ("a", "b", "one", "two"))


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
