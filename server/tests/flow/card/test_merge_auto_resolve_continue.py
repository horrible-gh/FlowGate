"""F179-3: card merge automatic resolution runs the same AI again inside one attempt while a run lowers the
conflicted file count (shared ``resolver_continue.decide``); a run that lowers nothing moves on as before.

The coordinator row, session and AI service are fakes; ``step`` is driven directly."""
from datetime import datetime, timedelta, timezone

import pytest

from flowgate.flow.card.merge import auto_resolve as ar

PROVIDER = {"id": "prov-a", "name": "A"}
WIRE_KEYS = {"state", "attempt", "max_attempts", "attempts", "unresolved", "phase", "waiting", "count"}


@pytest.fixture
def card(monkeypatch):
    data = dict(state="running", attempt=1, max_attempts=3, attempts=[], unresolved=[], phase="next", ai_run_id=None)
    world = {"left": [f"p{i}.txt" for i in range(5)], "records": {}, "started": [], "cancelled": [],
             "row": {"merge_id": 7, "group_id": "g1", "node_key": "n1", "attempt_id": "a1", "run_id": "flow-run",
                     "state": "running", "version": 1, "owner": None, "claim_until": 0, "data": data}}

    def save(row):
        row["version"] += 1
        row["state"] = row["data"]["state"]

    def start_run(**kwargs):
        run = {"run_id": f"ai-{len(world['started']) + 1}", "merge_id": kwargs["merge_id"]}
        world["started"].append({**kwargs, "run_id": run["run_id"]})
        ar.bind_run(run)  # admission records the run before the worker
        return run

    monkeypatch.setattr(ar, "get", lambda merge_id: world["row"])
    monkeypatch.setattr(ar, "save", save)
    monkeypatch.setattr(ar, "notify", lambda row: None)
    monkeypatch.setattr(ar, "cancel", lambda row: world["cancelled"].append(row["data"].get("ai_run_id")))
    monkeypatch.setattr(ar, "providers", lambda row: ({"project_id": "p1", "module": "m"}, "u1", dict(PROVIDER)))
    monkeypatch.setattr(ar.run_store, "run_by_id", lambda run_id: {"status": "running"})
    monkeypatch.setattr(ar.sessions, "get_session", lambda merge_id: {"merge_id": merge_id, "status": "open"})
    monkeypatch.setattr(ar.sessions, "session_context", lambda session: {})
    monkeypatch.setattr(ar.sessions, "remaining_conflicts", lambda merge_id: list(world["left"]))
    monkeypatch.setattr("flowgate.ai.invoke.repository.group_ai_leases.get_active", lambda group_id: None)
    monkeypatch.setattr("flowgate.ai.invoke.repository.ai_invoke_runs.get", lambda run_id: world["records"].get(run_id))
    monkeypatch.setattr("flowgate.ai.invoke.service.get_run_record", lambda run_id: world["records"].get(run_id))
    monkeypatch.setattr("flowgate.ai.invoke.service.start_run", start_run)
    monkeypatch.setattr("flowgate.flow.graph.engine.nodes.ai_node_starter.api_base_url",
                        lambda user_id=None: "http://127.0.0.1:8000/flowgate/api/v1")
    monkeypatch.setattr("flowgate.delivery.gate.git_routes._resolve_conflict_mention_builder", lambda **kwargs: kwargs)
    return world


def ends(world, run_id, solved, **record):
    world["left"] = world["left"][solved:]
    world["records"][run_id] = {"status": "finished", "provider": dict(PROVIDER), **record}


def ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_a_run_that_clears_some_files_runs_again_with_the_same_ai_in_the_same_attempt(card):
    row = card["row"]
    d = row["data"]
    ar.step(row)
    assert (d["attempt"], d["phase"], d["ai_run_id"], d["run_remaining"]) == (1, "waiting", "ai-1", 5)
    ends(card, "ai-1", 2, stop_code="turn_limit")
    ar.step(row)
    assert (d["attempt"], d["phase"], d["ai_run_id"], len(d["attempts"])) == (1, "prepare", None, 1)
    assert d["attempts"][0]["result"] == "running"
    ar.step(row)
    _, again = card["started"]
    assert (again["provider_id"], again["provider_pinned"]) == ("prov-a", True)
    assert (d["attempt"], d["phase"], d["ai_run_id"], d["run_remaining"], len(d["attempts"])) == (
        1, "waiting", "ai-2", 3, 1)
    assert set(ar.wire(row)) == WIRE_KEYS and ar.wire(row)["attempt"] == 1
    # 600 seconds count from this run's start, not the attempt's.
    d["attempts"][0]["started_at"] = ago(20)
    card["records"]["ai-2"] = {"status": "running", "provider": dict(PROVIDER)}
    ar.step(row)
    assert "timed_out" not in d and card["cancelled"] == []
    d["run_started_at"] = ago(11)
    ar.step(row)
    assert d["timed_out"] is True and card["cancelled"] == ["ai-2"]


def test_a_failed_run_that_cleared_a_file_runs_again(card):
    row = card["row"]
    ar.step(row)
    ends(card, "ai-1", 1, outcome="error", end_reason="provider_failed", error_message="overloaded")
    ar.step(row)
    ar.step(row)
    assert [r["run_id"] for r in card["started"]] == ["ai-1", "ai-2"]
    assert (row["data"]["attempt"], row["data"]["attempts"][0]["result"]) == (1, "running")


def test_a_run_that_clears_nothing_moves_to_the_next_attempt_as_before(card):
    row = card["row"]
    d = row["data"]
    ar.step(row)
    ends(card, "ai-1", 2, stop_code="turn_limit")
    ar.step(row)
    ar.step(row)
    ends(card, "ai-2", 0, stop_code="turn_limit")
    ar.step(row)
    assert d["attempts"][0]["result"] == "conflicts_left"
    assert (d["attempt"], d["phase"], d["ai_run_id"], len(card["started"])) == (1, "next", None, 2)
