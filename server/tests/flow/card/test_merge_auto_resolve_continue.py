"""A card merge retries the same AI in one attempt while the number of conflicts falls."""
from datetime import datetime, timedelta, timezone

from flowgate.flow.card.merge import auto_resolve as ar
from testkit.fakes.merge_resolver import PROVIDER, merge_card, resolver_request  # noqa: F401 (fixture)

WIRE_KEYS = {"state", "attempt", "max_attempts", "attempts", "unresolved", "phase", "waiting", "count"}


def ends(world, run_id, solved, **record):
    world["left"] = world["left"][solved:]
    world["records"][run_id] = {"status": "finished", "provider": dict(PROVIDER), **record}


def ago(minutes):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def test_a_run_that_clears_some_files_runs_again_with_the_same_ai_in_the_same_attempt(merge_card):
    row = merge_card["row"]
    d = row["data"]
    ar.step(row)
    assert (d["attempt"], d["phase"], d["ai_run_id"], d["run_remaining"]) == (1, "waiting", "ai-1", 5)
    ends(merge_card, "ai-1", 2, stop_code="turn_limit")
    ar.step(row)
    assert (d["attempt"], d["phase"], d["ai_run_id"], len(d["attempts"])) == (1, "prepare", None, 1)
    assert d["attempts"][0]["result"] == "running"
    ar.step(row)
    _, again = merge_card["started"]
    assert (again["provider_id"], again["provider_pinned"]) == ("prov-a", True)
    assert (d["attempt"], d["phase"], d["ai_run_id"], d["run_remaining"], len(d["attempts"])) == (
        1, "waiting", "ai-2", 3, 1)
    assert set(ar.wire(row)) == WIRE_KEYS and ar.wire(row)["attempt"] == 1
    # 600 seconds count from this run's start, not the attempt's.
    d["attempts"][0]["started_at"] = ago(20)
    merge_card["records"]["ai-2"] = {"status": "running", "provider": dict(PROVIDER)}
    ar.step(row)
    assert "timed_out" not in d and merge_card["cancelled"] == []
    d["run_started_at"] = ago(11)
    ar.step(row)
    assert d["timed_out"] is True and merge_card["cancelled"] == ["ai-2"]


def test_a_failed_run_that_cleared_a_file_runs_again(merge_card):
    row = merge_card["row"]
    ar.step(row)
    ends(merge_card, "ai-1", 1, outcome="error", end_reason="provider_failed", error_message="overloaded")
    ar.step(row)
    ar.step(row)
    assert [r["run_id"] for r in merge_card["started"]] == ["ai-1", "ai-2"]
    assert (row["data"]["attempt"], row["data"]["attempts"][0]["result"]) == (1, "running")


def test_a_run_that_clears_nothing_moves_to_the_next_attempt_as_before(merge_card):
    row = merge_card["row"]
    d = row["data"]
    ar.step(row)
    ends(merge_card, "ai-1", 2, stop_code="turn_limit")
    ar.step(row)
    ar.step(row)
    ends(merge_card, "ai-2", 0, stop_code="turn_limit")
    ar.step(row)
    assert d["attempts"][0]["result"] == "conflicts_left"
    assert (d["attempt"], d["phase"], d["ai_run_id"], len(merge_card["started"])) == (1, "next", None, 2)
