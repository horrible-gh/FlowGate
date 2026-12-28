"""Runs for the command result tests, whose cards have the same node keys in every run.

A card sent with the client key ``tmp_<32 hex>`` is stored as ``gn_<the same hex>``, so each alias of ``NUMBERS`` has
one fixed key. ``waiting`` (a person's cards), ``working`` (AI cards) and ``failed_cards`` start the run; ``run_event``,
``rejected``, ``command_record`` and ``launch_output`` add what a run would have recorded.
"""
from __future__ import annotations

NUMBERS = {"r": 1, "a": 2, "b": 3, "c": 4, "s": 5, "start": 6, "x": 7, "end": 8}
AI_NAME = "Expected AI"


def _hex(alias: str) -> str:
    return f"{NUMBERS[alias]:032x}"


def confirmed(flow: dict, user: dict, nodes: list[dict], edges) -> dict[str, str]:
    """Confirm ``nodes`` / ``edges`` as ``flow_graph.confirm`` does; returns ``{alias: node_key}``."""
    from testkit.seed import flow_graph

    graph = flow_graph.confirm(flow, user, [{**node, "alias": _hex(node["alias"])} for node in nodes],
                               [(_hex(source), _hex(target)) for source, target in edges])
    keys = {node["alias"]: graph["keys"][_hex(node["alias"])] for node in nodes}
    if keys != {alias: f"gn_{_hex(alias)}" for alias in keys}:
        raise AssertionError(f"the node keys are not the fixed ones: {keys}")
    return keys


def _requirement(flow: dict, user: dict) -> dict:
    from testkit.seed import documents

    return documents.create_document(flow, user, type_code="R", title="Requirement")


def linear(flow: dict, user: dict, count: int = 2) -> dict[str, str]:
    """``r -> a -> b ...``: a requirement and ``count`` work cards after it."""
    from testkit.seed import flow_graph

    aliases = ["r", "a", "b", "c"][:count + 1]
    return confirmed(flow, user, [flow_graph.root("r"), *(flow_graph.card(alias) for alias in aliases[1:])],
                     list(zip(aliases, aliases[1:])))


def role_ai(user: dict) -> dict:
    """A new AI that does all three roles of ``user``: the cards made afterwards are AI cards."""
    from testkit.seed import flow_graph, providers

    provider = providers.register_provider(name=AI_NAME)
    flow_graph.assign_ai_roles(user, provider)
    return provider


def working_line(flow: dict, user: dict, count: int = 2) -> dict:
    """``linear`` with AI cards after a written requirement: ``{"keys", "provider", "document"}``."""
    provider = role_ai(user)
    document = _requirement(flow, user)
    return {"keys": linear(flow, user, count), "provider": provider, "document": document}


def subflow_line(flow: dict, user: dict) -> dict[str, str]:
    """``r -> s -> b`` with ``start -> x -> end`` inside ``s``, the start and end card sent with it."""
    from testkit.seed import flow_graph

    _requirement(flow, user)
    inside = {"subflow_key": f"tmp_{_hex('s')}"}
    return confirmed(flow, user, [
        flow_graph.root("r"), flow_graph.subflow("s"), flow_graph.card("b"),
        {"alias": "start", "node_type": "subflow_start", "label": "Inside", **inside},
        {**flow_graph.card("x"), **inside},
        {"alias": "end", "node_type": "subflow_end", "label": "Inside", **inside},
    ], [("r", "s"), ("s", "b"), ("start", "x"), ("x", "end")])


def waiting(flow: dict, user: dict) -> dict:
    """The run waits for a person to do card ``a``: ``{"keys", "run_id"}``."""
    from testkit.seed import flow_graph

    _requirement(flow, user)
    keys = linear(flow, user)
    return {"keys": keys, "run_id": flow_graph.start(flow, user)["run_id"]}


def working(flow: dict, user: dict) -> dict:
    """The AI of card ``a`` works in a full command: ``working_line`` with ``run_id``."""
    from testkit.seed import flow_graph

    line = working_line(flow, user)
    return {**line, "run_id": flow_graph.start(flow, user, mode="full")["run_id"]}


def failed_cards(flow: dict, user: dict, ai_starts, failures: int = 2) -> dict:
    """AI cards ``a`` and ``b`` after the requirement, the first ``failures`` of which could not be started."""
    from testkit.seed import flow_graph

    provider = role_ai(user)
    _requirement(flow, user)
    keys = confirmed(flow, user, [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b")],
                     [("r", "a"), ("r", "b")])
    for _ in range(failures):
        ai_starts.fail_next()
    return {"keys": keys, "provider": provider, "run_id": flow_graph.start(flow, user, mode="full")["run_id"]}


def run_event(run_id: str, cause: str, reason: str | None, **extra) -> None:
    """A run event that leaves the run's status as it is."""
    from flowgate.flow.card.settings.runtime import run_steps

    run_steps.append_run_event(run_id, cause, reason, extra)


def rejected(run_id: str, node_key: str, reason: str) -> None:
    """The open card was rejected with ``reason``. No service of today makes this state."""
    from flowgate.flow.graph.engine.run import events
    from flowgate.flow.graph.store import run_store
    from testkit.seed import flow_graph_release

    seq = int(run_store.run_by_id(run_id)["last_event_seq"]) + 1
    run_store.append_event(run_id, seq, events.NODE_STATE, {}, node_key=node_key, from_status="open",
                           to_status="rejected", cause="review_rejected", result_doc_id=None, canvas_state=None,
                           actor_user_id=None, reason=reason)
    flow_graph_release.set_status(run_id, node_key, "rejected")


def handed_question(document: dict, user: dict, responder_run: str) -> int:
    """A question of the card's AI whose automatic responder handed it to a person; returns its item id."""
    from testkit import questions
    from testkit.seed import flow_graph

    (item_id,) = flow_graph.ai_question(document["doc_id"], user, "aiv_asker")
    if not questions.claim(item_id, responder_run):
        raise AssertionError(f"question {item_id} was not claimed")
    questions.escalate(document, item_id, responder_run)
    return item_id


def command_record(run_id: str, node_key: str, inv_id: str, result: str = "succeeded", *, at: str | None = None,
                   **fields) -> None:
    """Store the AI launch record ``inv_id`` of the card, made at ``at`` (now without it) on the run's own clock.

    It names no execution and no attempt, so its command is told by its time. A launch that ended ended at the next
    time of the clock; a refused start has no start time. ``fields`` override any column."""
    from flowgate.ai.roles import record_store
    from flowgate.flow.graph.store import run_store
    from testkit.seed import ai_roles

    at = at or run_store.utc_now_ms()
    group_id = run_store.run_by_id(run_id)["group_id"]
    target = {"inv_id": inv_id, "target_group_id": group_id, "target_graph_run_id": run_id, "target_node_key": node_key,
              "target_attempt_id": None}
    times = {"created_at": at, "updated_at": at, "started_at": at}
    if result == "admission_refused":
        record = ai_roles.refused_record(**target)
        times.update(started_at=None, ended_at=at)
    else:
        record = ai_roles.invocation_record(ai_run_id=f"aiv_{inv_id}", **target)
        if result != "running":
            record = ai_roles.ended(record, result)
            times.update(ended_at=run_store.utc_now_ms())
    record = {**record, **times, **fields}
    record["unit_kind"], parts = record_store.unit_key(record)
    record["unit_key_hash"] = record_store.unit_key_hash(parts)
    if not record_store.write_record(record):
        raise AssertionError(f"record {inv_id} was not stored")


def launch_output(inv_id: str, **fields) -> None:
    """The stored output of the launch ``inv_id`` (``body``, ``stderr_tail``, ``detail`` ...)."""
    from flowgate.ai.roles import record_store
    from flowgate.flow.graph.store import run_store

    output = {"inv_id": inv_id, "ai_run_id": f"aiv_{inv_id}", "launch_no": 1, "created_at": run_store.utc_now_ms()}
    if not record_store.write_output({**output, **fields}):
        raise AssertionError(f"the output of {inv_id} was not stored")


def attachment_request(flow: dict, run_id: str, node_key: str, number: int = 1) -> None:
    """An attachment of the card's AI that waits for a person's decision; ``run_id`` may be another run of the Flow."""
    from flowgate.workspace.document.attachments.repository import attachment_upload_requests

    attachment_upload_requests.create(
        request_id=f"request-{number}", project_id=flow["project_id"], group_id=flow["group_id"], origin="card",
        target_flow_id=flow["group_id"], target_node_key=node_key, graph_run_id=run_id,
        original_filename="report.md", filename="report.md", size=1, content_type="text/markdown",
        content_sha256="0" * 64, staging_path=f"request-{number}/report.md", expires_at="2099-01-01T00:00:00+00:00")
