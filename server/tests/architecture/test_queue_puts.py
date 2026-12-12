"""A module that creates an ``asyncio.Queue`` never awaits ``put`` on it.

``await queue.put(...)`` parks forever on a full queue. The event publisher once did that while holding its lock,
so one browser tab that stopped reading stalled every publish and subscribe of the process. A queue owner offers
with ``put_nowait`` (dropping the oldest entry when full) instead. Only modules that create a queue are scanned:
``await client.put(url)`` elsewhere is an HTTP request.
"""
import ast

PUBLISHER = "flowgate/infra/events/publisher.py"


def creates_queue(tree: ast.Module) -> bool:
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Queue"
               and isinstance(node.func.value, ast.Name) and node.func.value.id == "asyncio"
               for node in ast.walk(tree))


def awaited_puts(tree: ast.Module) -> list[int]:
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Await) and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "put"]


def queue_owners(sources) -> list[str]:
    return [path for path in sources.paths("flowgate/")
            if "asyncio.Queue" in sources.text[path] and sources.tree(path) is not None
            and creates_queue(sources.tree(path))]


def test_scan_reaches_the_event_publisher(sources):
    assert PUBLISHER in queue_owners(sources)


def test_no_queue_owner_awaits_a_put(sources):
    offenders = [f"{path}:{line}" for path in queue_owners(sources) for line in awaited_puts(sources.tree(path))]

    assert offenders == []


def test_awaited_put_is_found_and_put_nowait_is_not():
    blocking = ast.parse("import asyncio\nq = asyncio.Queue(1)\nasync def f(e):\n    await q.put(e)\n")
    offering = ast.parse("import asyncio\nq = asyncio.Queue(1)\ndef f(e):\n    q.put_nowait(e)\n")

    assert creates_queue(blocking) and awaited_puts(blocking) == [4]
    assert creates_queue(offering) and awaited_puts(offering) == []
