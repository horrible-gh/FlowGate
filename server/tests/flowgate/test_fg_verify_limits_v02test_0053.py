"""flowgate.v02test.0053 (1-A): a run card's two verification options and ``resolve_verify_limits``.

- ``verify_max_runs`` (1 or more, default 10) and ``verify_run_sec`` (60..1800 seconds, default 300): run card only.
- ``resolve_verify_limits``: the card's value, else the default; 1800-second ceiling; a TS / gate is never read.
- The chat's settings audit accepts both fields and still refuses an unknown one.
"""
from __future__ import annotations

import sqlite3

import pytest

from test_fg_card_settings import (  # noqa: F401 — fixtures used by name
    FA, FB, _sql, db_path, decided, env, get_settings, legacy_cards, node, placed, put_draft, setting, stored_rows,
)

pytestmark = pytest.mark.usefixtures("legacy_cards")

RUNS, SEC = "verify_max_runs", "verify_run_sec"


def _old_system_rows(runs=None, timeout=None):
    """Rows an older server stored in the system settings (no longer read)."""
    from flowgate.account.settings.repository import system_settings as db

    if runs is not None:
        db.set_value("verify_max_runs", str(runs), "integer")
    if timeout is not None:
        db.set_value("verify_run_timeout_sec", str(timeout), "integer")


def _limits(flow, key):
    from flowgate.flow.card.settings import verify_limits

    got = verify_limits.resolve_verify_limits(flow, key)
    return got.max_runs, got.run_timeout_sec


def _put(flow, key, field, value):
    """A raw row, bypassing the API's checks (a hand-edited or old row)."""
    from flowgate.flow.card.settings import repository
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard

    with_flow_guard(flow, lambda: repository.put(flow, key, field, value, "u_kim"))


def _check(field, value):
    from flowgate.flow.card.settings import fields as f

    return f.check_value(f.field_of(f.RUN, field), value, repeat_choices=(),
                         team_exists=lambda _: False, ai_exists=lambda _: False)


# ── the fields (pure) ────────────────────────────────────────────────────────

def test_only_a_run_card_has_the_two_verify_options():
    from flowgate.flow.card.settings import fields as f

    names = [x.name for x in f.fields_of(f.RUN)]
    assert RUNS in names and SEC in names and names.index(RUNS) < names.index(SEC)
    for kind in (f.TEST, f.PLAN, f.CHECK, f.REQUIREMENT):
        other = [x.name for x in f.fields_of(kind)]
        assert RUNS not in other and SEC not in other
    runs, sec = f.field_of(f.RUN, RUNS), f.field_of(f.RUN, SEC)
    assert (runs.default, sec.default) == (10, 300)
    assert f.choices_of(runs, ()) == [1, 2, 3, 5, 10] and f.choices_of(sec, ()) is None


@pytest.mark.parametrize("value", [1, 3, 7, 999, 1000, 123456])
def test_a_count_of_1_or_more_is_a_value(value):
    assert _check(RUNS, value) == value


@pytest.mark.parametrize("value", [0, -1, "3", 3.0, True])
def test_any_other_count_is_out_of_range(value):
    from flowgate.flow.card.settings import fields as f

    with pytest.raises(f.InvalidValue) as caught:
        _check(RUNS, value)
    assert caught.value.reason == "out_of_range"


@pytest.mark.parametrize("value, saved", [(60, 60), (1020, 1020), (1800, 1800), (59, 60), (0, 60), (-3, 60), (1801, 1800)])
def test_seconds_are_moved_into_60_to_1800(value, saved):
    assert _check(SEC, value) == saved


@pytest.mark.parametrize("value", ["300", 5.5, False])
def test_seconds_that_are_not_a_whole_number_are_refused(value):
    from flowgate.flow.card.settings import fields as f

    with pytest.raises(f.InvalidValue) as caught:
        _check(SEC, value)
    assert caught.value.reason == "not_an_integer"


def test_the_run_plan_does_not_turn_the_verify_options_into_an_execution_budget():
    from flowgate.flow.card.settings import fields as f

    assert f.run_plan(f.RUN, {}) == {"settings": {}, "step_timeout_sec": 14400, "restart_max": 3}
    plan = f.run_plan(f.RUN, {RUNS: 5, SEC: 600})
    assert plan["step_timeout_sec"] == 14400 and plan["restart_max"] == 3


# ── the API: read / write one value at a time ────────────────────────────────

def test_a_run_card_reads_the_options_unset_and_saves_each_at_once(env):
    key = placed(env, FB, "T")
    body = get_settings(env, FB, key)
    assert body["fields"][RUNS] == {"value": 10, "stored": False, "default": 10, "choices": [1, 2, 3, 5, 10]}
    assert body["fields"][SEC] == {"value": None, "stored": False, "default": 300, "choices": None}
    version = body["settings_version"]

    one = setting(env, FB, key, RUNS, 5)
    assert one["fields"][RUNS]["value"] == 5 and one["fields"][RUNS]["stored"] is True
    assert one["settings_version"] == version + 1
    sec = setting(env, FB, key, SEC, 1020)
    assert sec["fields"][SEC]["value"] == 1020 and sec["clamped"] is False
    assert stored_rows(env, FB, key) == {(key, SEC): "1020", (key, RUNS): "5"}
    back = setting(env, FB, key, RUNS, None)                                   # null: the default again
    assert back["fields"][RUNS]["stored"] is False and back["fields"][RUNS]["value"] == 10
    assert stored_rows(env, FB, key) == {(key, SEC): "1020"}


def test_seconds_out_of_range_are_saved_at_the_edge(env):
    key = placed(env, FB, "T")
    low = setting(env, FB, key, SEC, 30)
    assert low["clamped"] is True and low["fields"][SEC]["value"] == 60
    assert stored_rows(env, FB, key) == {(key, SEC): "60"}


@pytest.mark.parametrize("field, value, reason", [
    (RUNS, 0, "out_of_range"), (RUNS, -2, "out_of_range"), (RUNS, "3", "out_of_range"), (RUNS, True, "out_of_range"),
    (SEC, "600", "not_an_integer"), (SEC, 2.5, "not_an_integer"), (SEC, True, "not_an_integer"),
])
def test_a_value_that_is_not_valid_is_refused_and_writes_nothing(env, field, value, reason):
    key = placed(env, FB, "T")
    before = get_settings(env, FB, key)
    refused = setting(env, FB, key, field, value, expect=422)
    assert refused["error"]["code"] == "invalid_request"
    assert refused["error"]["params"]["errors"] == [{"field": "value", "reason": reason}]
    assert stored_rows(env, FB, key) == {} and get_settings(env, FB, key)["settings_version"] == before["settings_version"]


def test_a_test_card_and_a_gate_have_no_such_setting(env):
    first = put_draft(env, FB, 0, [node("tmp_ts", "TS"), node("tmp_g", None, "gate")])
    for key in first["key_map"].values():
        for field, value in ((RUNS, 5), (SEC, 300)):
            refused = setting(env, FB, key, field, value, expect=422)
            assert refused["error"]["params"]["errors"][0]["reason"] == "not_a_setting_of_this_card"
        assert RUNS not in get_settings(env, FB, key)["fields"]
    assert stored_rows(env, FB) == {}


# ── resolve_verify_limits ────────────────────────────────────────────────────

def test_the_card_value_wins_else_the_card_default(env):
    from flowgate.flow.card.settings import verify_limits

    key = placed(env, FB, "T")
    assert _limits(FB, key) == (10, 300)
    _old_system_rows(runs=7, timeout=600)
    assert _limits(FB, key) == (10, 300)                                         # old system rows are not read
    setting(env, FB, key, RUNS, 5)
    assert _limits(FB, key) == (5, 300)
    setting(env, FB, key, SEC, 180)
    assert _limits(FB, key) == (5, 180)
    setting(env, FB, key, RUNS, None)
    setting(env, FB, key, SEC, None)
    assert _limits(FB, key) == (10, 300)
    assert verify_limits.resolve_verify_limits(FB, key) == verify_limits.VerifyLimits(max_runs=10, run_timeout_sec=300)
    assert verify_limits.default_limits() == verify_limits.VerifyLimits(max_runs=10, run_timeout_sec=300)


def test_one_verification_never_exceeds_1800_seconds(env):
    key = placed(env, FB, "T")
    setting(env, FB, key, SEC, 1800)
    assert _limits(FB, key)[1] == 1800
    _put(FB, key, SEC, 3600)                                                    # a hand-edited row is cut to it
    assert _limits(FB, key)[1] == 1800


def test_a_value_that_is_not_valid_is_not_set(env):
    key = placed(env, FB, "T")
    for field, bad in ((RUNS, 0), (RUNS, -1), (RUNS, "5"), (RUNS, True), (RUNS, None),
                       (SEC, "600"), (SEC, 2.5), (SEC, False), (SEC, None)):
        _put(FB, key, field, bad)
    assert _limits(FB, key) == (10, 300)
    _put(FB, key, RUNS, 12)
    assert _limits(FB, key) == (12, 300)                                        # the valid one still counts


def test_an_old_minutes_value_is_read_as_seconds(env):
    key = placed(env, FB, "T")
    _put(FB, key, "verify_run_minutes", 3)                                      # a row left from before migration 216
    assert _limits(FB, key) == (10, 180)
    _put(FB, key, SEC, 240)
    assert _limits(FB, key) == (10, 240)                                        # seconds win over minutes
    other = placed(env, FA, "T")
    assert setting(env, FA, other, "verify_run_minutes", 2)["fields"][SEC]["value"] == 120


def test_a_count_above_999_is_a_value_not_a_fallback(env):
    key = placed(env, FB, "T")
    assert setting(env, FB, key, RUNS, 1000)["fields"][RUNS]["value"] == 1000
    assert _limits(FB, key) == (1000, 300)
    _put(FB, key, RUNS, 100000)
    assert _limits(FB, key) == (100000, 300)


def test_a_test_card_is_never_read_and_an_unknown_card_has_the_card_default(env):
    first = put_draft(env, FB, 0, [node("tmp_ts", "TS"), node("tmp_g", None, "gate"), node("tmp_x", None, "custom")])
    ts, gate, custom = (first["key_map"][k] for k in ("tmp_ts", "tmp_g", "tmp_x"))
    for key in (ts, gate):                                                      # rows the API would refuse
        _put(FB, key, RUNS, 9)
        _put(FB, key, SEC, 1200)
        assert _limits(FB, key) == (10, 300)
    assert _limits(FB, "no_such_card") == (10, 300) and _limits("no.such.flow", ts) == (10, 300)
    setting(env, FB, custom, RUNS, 2)                                           # a palette [+] card is a run card
    assert _limits(FB, custom) == (2, 300)


def test_the_card_value_is_per_flow_and_per_card(env):
    a = placed(env, FA, "T")
    b = placed(env, FB, "T")
    setting(env, FA, a, RUNS, 8)
    assert _limits(FA, a) == (8, 300) and _limits(FB, b) == (10, 300)
    assert _limits(FB, a) == (10, 300)                                           # same key, another flow


# ── the chat's settings audit (migrations 201, 216) ──────────────────────────

def _audit_insert(db, field, audit_id):
    _sql(db, "INSERT INTO chat_card_setting_audit (audit_id, group_id, node_key, field, before_json, after_json, changed,"
             " settings_version, token_id, ai_run_id, chat_doc_id, actor_user_id, created_at)"
             " VALUES (?, ?, 'n1', ?, NULL, '{}', 1, 1, 't', 'r', 'ch', 'u_kim', 'now')", (audit_id, FA, field))


def test_the_chat_settings_audit_accepts_the_two_verify_fields_and_keeps_its_check(env):
    for i, field in enumerate(("review_count", "restart", "time_limit_sec", RUNS, SEC)):
        _audit_insert(env["db"], field, f"a{i}")
    assert [r["field"] for r in _sql(env["db"], "SELECT field FROM chat_card_setting_audit ORDER BY audit_id")] == [
        "review_count", "restart", "time_limit_sec", RUNS, SEC]
    for i, field in enumerate(("hold", "verify_run_minutes")):                  # an unknown and an old name
        with pytest.raises(sqlite3.IntegrityError):
            _audit_insert(env["db"], field, f"x{i}")
    triggers = _sql(env["db"], "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'trg_chat_card_setting_audit%'")
    assert [t["name"] for t in triggers] == ["trg_chat_card_setting_audit_group_deleted"]
    indexes = _sql(env["db"], "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'idx_chat_card_setting_audit_card'")
    assert len(indexes) == 1
    _sql(env["db"], "DELETE FROM groups WHERE group_id = ?", (FA,))               # the trigger cleans the audit up
    assert _sql(env["db"], "SELECT COUNT(*) AS n FROM chat_card_setting_audit")[0]["n"] == 0
