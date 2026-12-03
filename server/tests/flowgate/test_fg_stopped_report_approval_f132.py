"""F132: the Graph card panel approval runs the stopped attempt's commit and signals after it.

``decisions.write`` approved a report without ever reaching the TR commit hook, and its only canvas event left
before any commit existed, so the card's 반영결과 line kept "아직 커밋 없음". Isolated HTTP + real migrated SQLite
(0126 fixtures); the commit itself is covered with real Git in
``tests/regression/graph_attempt/test_stopped_attempt_approval_commit_f132.py``.
"""
import pytest

from test_fg_document_decisions_0126 import (  # noqa: F401
    FA, _h, _sql, db_path, decided, edge, env, legacy_cards, node, put_draft,
    decisions_env, _card, _get, _post, _request,
)

pytestmark = pytest.mark.usefixtures("legacy_cards")

PAYLOAD = {"committed": True, "commit": "c30d238", "subject": "fix: stopped work", "skipped_reason": None,
           "excluded_artifact_count": 0, "excluded_artifacts": [], "quiet": False,
           "reported_diff": {"unreported": [], "missing": []}}


def _canvas(events):
    return [ev for ev in events if ev.event_type == "graph_canvas_changed"]


def test_report_approval_commits_outside_the_guard_and_signals_after(decisions_env, monkeypatch):
    from flowgate.delivery.report.commit import commit as tr_commit
    from flowgate.infra.db.connection import in_transaction
    env = decisions_env
    key = _card(env)
    report = _get(env, key)["documents"]["report"]["doc_id"]
    calls = []

    def approved(flow_id, doc_id):
        assert not in_transaction()                       # Git never runs inside the Flow guard
        assert _get(env, key)["documents"]["report"]["doc_review_status"] == "approved"   # the approval is durable
        calls.append((flow_id, doc_id, len(env["events"])))
        return dict(PAYLOAD)

    monkeypatch.setattr(tr_commit, "on_graph_report_approved", approved)
    body = _request(env, key)
    result = _post(env, key, body)
    assert [call[:2] for call in calls] == [(FA, report)]
    assert result["tr_commit"] == PAYLOAD
    later = _canvas(env["events"][calls[0][2]:])
    assert len(later) == 1 and later[0].payload["reason"] == "documents" and later[0].payload["flow_id"] == FA
    # the same request again is a replay: no second commit
    replay = _post(env, key, body)
    assert replay["replayed"] and "tr_commit" not in replay and len(calls) == 1


def test_a_report_with_nothing_to_commit_adds_no_signal_and_no_field(decisions_env, monkeypatch):
    from flowgate.delivery.report.commit import commit as tr_commit
    env = decisions_env
    key = _card(env)
    seen = []

    def approved(flow_id, doc_id):
        seen.append(len(env["events"]))
        return None

    monkeypatch.setattr(tr_commit, "on_graph_report_approved", approved)
    result = _post(env, key, _request(env, key))
    assert seen and "tr_commit" not in result
    assert _canvas(env["events"][seen[0]:]) == []


def test_a_rejection_never_reaches_the_commit(decisions_env, monkeypatch):
    from flowgate.delivery.report.commit import commit as tr_commit
    env = decisions_env
    key = _card(env)
    called = []
    monkeypatch.setattr(tr_commit, "on_graph_report_approved", lambda *a: called.append(a))
    _post(env, key, _request(env, key))
    assert len(called) == 1
    _post(env, key, _request(env, key, "report", "reject", "reject1"))
    assert len(called) == 1
