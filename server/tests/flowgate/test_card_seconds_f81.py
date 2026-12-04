"""F81 seconds contract: actual settings routes, chat writes, SQLite migration and execution sinks."""
import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_fg_card_settings import (
    FA, FB, db_path, decided, env, get_settings, legacy_cards, node, put_draft, setting,
)
from test_chat_card_roles_v02gui_0028 import guard, _caller
from test_chat_card_run_settings_v02gui_0032 import _place, _setting_audit


@pytest.fixture(autouse=True)
def preserve_generated_environment():
    name = "FLOWGATE_AGENT_PEPPER_ID"
    before = os.environ.get(name)
    yield
    if before is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = before


def test_seconds_write_read_legacy_and_clamp(env):
    from flowgate.flow.card.settings import fields, verify_limits
    key = put_draft(env, FB, 0, [node("tmp_work", "T")])["key_map"]["tmp_work"]
    shown = get_settings(env, FB, key)["fields"]
    # nothing stored: value null, default = what a run uses (no own default here: the system's)
    assert [shown[n]["value"] for n in ("time_limit_sec", "verify_run_sec")] == [None, None]
    assert [shown[n]["stored"] for n in ("time_limit_sec", "verify_run_sec")] == [False, False]
    assert shown["time_limit_sec"]["default"] == 14400
    assert shown["verify_run_sec"]["default"] == 300
    assert "time_limit" not in shown and "verify_run_minutes" not in shown
    result = setting(env, FB, key, "time_limit", 45)
    assert result["fields"]["time_limit_sec"]["value"] == 2700
    assert result["clamped"] is False
    result = setting(env, FB, key, "verify_run_sec", 1901)
    assert result["clamped"] is True and result["fields"]["verify_run_sec"]["value"] == 1800
    assert verify_limits.resolve_verify_limits(FB, key).run_timeout_sec == 1800
    result = setting(env, FB, key, "time_limit_sec", 1)
    assert result["clamped"] is True and result["fields"]["time_limit_sec"]["value"] == 1800
    assert fields.run_plan(fields.RUN, {"time_limit": 45})["step_timeout_sec"] == 2700
    assert fields.run_plan(fields.PLAN, {"time_limit_sec": 2345})["step_timeout_sec"] == 2345


@pytest.mark.parametrize("value", [True, 1.5, "120"])
def test_seconds_reject_non_integer(value):
    from flowgate.flow.card.settings import fields as f
    with pytest.raises(f.InvalidValue):
        f.check_value(f.field_of(f.TEST, "ai_judge_run_sec"), value,
                      repeat_choices=(), team_exists=lambda _: True, ai_exists=lambda _: True)


def test_ts_defaults_and_mode_preserves_count(env):
    key = put_draft(env, FB, 0, [node("tmp_test", "TS")])["key_map"]["tmp_test"]
    shown = get_settings(env, FB, key)["fields"]
    assert [shown[n]["value"] for n in ("ai_judge_mode", "ai_judge_run_sec", "ai_judge_runs")] == ["case_count", None, 5]
    assert shown["ai_judge_run_sec"]["default"] == 300 and shown["ai_judge_run_sec"]["stored"] is False
    # F81: a code case has its own time limit; the card no longer has one.
    assert "auto_case_timeout_sec" not in shown
    setting(env, FB, key, "ai_judge_runs", 9)
    setting(env, FB, key, "ai_judge_mode", "fixed")
    shown = setting(env, FB, key, "ai_judge_mode", "case_count")["fields"]
    assert shown["ai_judge_runs"]["value"] == 9
    assert "verify_run_sec" not in shown


def test_chat_placement_patch_and_audit(env, decided, guard):
    from flowgate.interaction.chat.control import card_roles
    cards = _place([{"label": "work", "settings": {"time_limit": 240, "verify_run_minutes": 1}},
                    {"label": "test", "doc_type": "TS", "settings": {
                     "ai_judge_mode": "fixed", "ai_judge_run_sec": 5, "ai_judge_runs": 7}}])["cards"]
    assert cards[0]["settings"]["time_limit_sec"] == 14400
    assert cards[1]["clamped"] is True
    key = cards[1]["node_key"]
    read = card_roles.view(_caller(), key)
    assert read["settings"]["ai_judge_run_sec"]["value"] == 60
    assert "auto_case_timeout_sec" not in read["settings"]
    changed = card_roles.change(_caller(), key, {"settings": {"ai_judge_mode": "case_count", "ai_judge_run_sec": 5000},
                                                "expected_settings_version": read["settings_version"]})
    assert changed["clamped"] is True
    assert changed["settings"]["ai_judge_run_sec"]["value"] == 1800
    assert changed["settings"]["ai_judge_runs"]["value"] == 7
    assert {r["field"] for r in _setting_audit(key)} >= {"ai_judge_mode", "ai_judge_run_sec", "ai_judge_runs"}


def test_migration_converts_rows_and_audit_without_double_conversion():
    root = Path(__file__).resolve().parents[2] / "sql/migrations/sqlite"
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE groups(group_id TEXT PRIMARY KEY);
    INSERT INTO groups VALUES ('g');
    CREATE TABLE graph_node_settings(group_id TEXT, node_key TEXT, field TEXT, value_json TEXT,
        updated_at TEXT, updated_by TEXT, PRIMARY KEY(group_id,node_key,field));
    CREATE TABLE chat_card_setting_audit(audit_id TEXT PRIMARY KEY, group_id TEXT, node_key TEXT,
        field TEXT, before_json TEXT, after_json TEXT, changed INTEGER, settings_version INTEGER,
        token_id TEXT, ai_run_id TEXT, chat_doc_id TEXT, actor_user_id TEXT, created_at TEXT);
    INSERT INTO graph_node_settings VALUES ('g','n','time_limit','240','now','u');
    INSERT INTO graph_node_settings VALUES ('g','n','verify_run_minutes','1','now','u');
    INSERT INTO graph_node_settings VALUES ('g','both','time_limit','30','now','u');
    INSERT INTO graph_node_settings VALUES ('g','both','time_limit_sec','2500','now','u');
    """)
    db.execute("INSERT INTO chat_card_setting_audit VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               ('a','g','n','verify_run_minutes',json.dumps({'value': 1, 'stored': False}),
                json.dumps({'value': 3, 'stored': True}),1,1,None,None,'ch','u','now'))
    db.commit()
    migration = (root / "216_card_settings_seconds.sql").read_text()
    for _ in range(2):
        db.executescript(migration)
        rows = {(n,f): json.loads(v) for n,f,v in db.execute("SELECT node_key,field,value_json FROM graph_node_settings")}
        assert rows == {('n','time_limit_sec'):14400,('n','verify_run_sec'):60,('both','time_limit_sec'):2500}
        field,before,after = db.execute("SELECT field,before_json,after_json FROM chat_card_setting_audit").fetchone()
        assert field == 'verify_run_sec' and json.loads(before)['value'] == 60 and json.loads(after)['value'] == 180
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE chat_card_setting_audit SET field='unknown'")


def test_execution_budget_counts_only_non_automatic_cases(monkeypatch):
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.flow.card.documents import repository as docs
    from flowgate.flow.card.settings import repository
    doc = {'group_id':'g','doc_id':'ts'}
    stored = {}
    monkeypatch.setattr(docs, 'rows', lambda _: [{'node_key':'n','doc_id':'ts','slot':'scenario'}])
    monkeypatch.setattr(repository, 'values', lambda *_: stored)
    cases = [{'execution_mode': x} for x in ('automated','manual','ai','external')]
    budget = runner.execution_time_settings(doc, cases)
    assert budget['ai_judge_runs'] == 3 and budget['ai_judge_timeout_sec'] == 900
    assert runner.execution_time_settings(doc, cases[:1])['ai_judge_runs'] == 1
    stored.update(ai_judge_mode='fixed', ai_judge_runs=5, ai_judge_run_sec=150, auto_case_timeout_sec=90)
    budget = runner.execution_time_settings(doc, cases)
    assert budget['ai_judge_timeout_sec'] == 750 and budget['auto_case_timeout_sec'] == 90
    stored['ai_judge_mode'] = 'case_count'
    assert runner.execution_time_settings(doc, [])['ai_judge_runs'] == 1
    assert stored['ai_judge_runs'] == 5


def test_automatic_adapter_uses_card_timeout(monkeypatch):
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.ai.invoke import spec_execution as spec
    monkeypatch.setattr(spec.db_test_runs, 'get_run', lambda _: {'doc_id':'ts'})
    monkeypatch.setattr(spec.db_docs, 'get_by_id', lambda _: {'doc_id':'ts'})
    monkeypatch.setattr(runner, 'automatic_case_timeout', lambda doc: 150)
    assert spec._automatic_timeout(SimpleNamespace(run_id='r')) == 150
    assert spec._automatic_timeout(None) == 300


def test_automatic_timeout_reaches_spawn_and_wait(monkeypatch, tmp_path):
    import threading
    from flowgate.ai.invoke import spec_execution as spec
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.report.self_check import executor
    observed = []
    monkeypatch.setattr(spec, '_automatic_timeout', lambda active: 150)
    monkeypatch.setattr(spec, '_python', lambda env: 'python')
    monkeypatch.setattr(runner, '_allocate_port', lambda: 12345)
    monkeypatch.setattr(runner, '_execution_env', lambda *_: {})
    monkeypatch.setattr(spec.process_runner, 'child_env', lambda env, **kw: env)
    monkeypatch.setattr(runner, '_set_current_control', lambda *_: None)
    monkeypatch.setattr(runner, '_clear_current_control', lambda *_: None)
    control = SimpleNamespace(close=lambda: None)
    def spawn(argv, cwd, env, timeout, run_id):
        observed.append(('spawn', timeout))
        return control, None
    def wait(control, timeout, cancelled):
        observed.append(('wait', timeout))
        return SimpleNamespace(stdout_tail='', stderr_tail='', timed_out=False, exit_code=0)
    monkeypatch.setattr(executor, 'spawn', spawn)
    monkeypatch.setattr(executor, 'wait', wait)
    active = SimpleNamespace(run_id='r', cancel_event=threading.Event())
    result, _, code, _ = spec.ExistingRunnerAdapter.run_pytest('test.py::test_one', tmp_path, tmp_path, active)
    assert (result, code) == ('pass', 0)
    assert observed == [('spawn', 150), ('wait', 150)]


def test_case_timeout_comes_from_the_case_then_the_card_then_the_default(monkeypatch):
    from flowgate.ai.invoke import spec_execution as spec
    monkeypatch.setattr(spec, '_automatic_timeout', lambda active: 300)
    assert spec._case_timeout({'timeout_sec': 600}, None) == 600
    assert spec._case_timeout({'timeout_sec': 5}, None) == 60
    assert spec._case_timeout({'timeout_sec': 99999}, None) == 1800
    assert spec._case_timeout({'timeout_sec': None}, None) == 300
    assert spec._case_timeout(None, None) == 300


def test_case_timeout_reaches_run_command(monkeypatch, tmp_path):
    import threading
    from flowgate.ai.invoke import spec_execution as spec
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.report.self_check import executor
    observed = []
    monkeypatch.setattr(spec, '_automatic_timeout', lambda active: 120)
    monkeypatch.setattr(runner, '_allocate_port', lambda: 12345)
    monkeypatch.setattr(runner, '_execution_env', lambda *_: {})
    monkeypatch.setattr(spec.process_runner, 'child_env', lambda env, **kw: env)
    monkeypatch.setattr(spec.command_policy, 'controlled_path', lambda root, path: ('', None))
    monkeypatch.setattr(spec.command_policy, 'validate_cwd', lambda root, cwd: root)
    monkeypatch.setattr(spec.command_policy, 'resolve_command',
                        lambda program, args, root, path: SimpleNamespace(executable=program, argv_prefix=[]))
    monkeypatch.setattr(runner, '_set_current_control', lambda *_: None)
    monkeypatch.setattr(runner, '_clear_current_control', lambda *_: None)
    control = SimpleNamespace(close=lambda: None)
    def spawn(argv, cwd, env, timeout, run_id):
        observed.append(('spawn', timeout))
        return control, None
    def wait(control, timeout, cancelled):
        observed.append(('wait', timeout))
        return SimpleNamespace(stdout_tail='', stderr_tail='', timed_out=True, exit_code=None)
    monkeypatch.setattr(executor, 'spawn', spawn)
    monkeypatch.setattr(executor, 'wait', wait)
    active = SimpleNamespace(run_id='r', cancel_event=threading.Event())
    loc = {'command': {'program': 'echo', 'args': ['x'], 'cwd': '.'}, 'path': None}
    result = spec.ExistingRunnerAdapter.run_command({'case_id': 'TC-1', 'timeout_sec': 600}, loc, tmp_path, tmp_path,
                                                    active, submitted_by='u', source_identity=None)
    assert observed == [('spawn', 600), ('wait', 600)]
    assert result['status'] == 'BLOCKED' and result['actual'] == 'timeout after 600s'


def test_case_timeout_round_trips_in_the_scenario_document():
    from flowgate.delivery.verify.runs import spec as s
    cases, errors = s.validate_cases_payload([
        {'case_id': 'TC-1', 'title': 'code', 'procedure': 'p', 'expected': 'e', 'check': 'code',
         'run_command': 'echo ok', 'timeout_sec': 600},
        {'case_id': 'TC-2', 'title': 'manual', 'procedure': 'p', 'expected': 'e', 'check': 'manual',
         'checker': 'human', 'timeout_sec': 600},
        {'case_id': 'TC-3', 'title': 'too long', 'procedure': 'p', 'expected': 'e', 'check': 'code',
         'run_command': 'echo ok', 'timeout_sec': 99999},
        {'case_id': 'TC-4', 'title': 'none', 'procedure': 'p', 'expected': 'e', 'check': 'code',
         'run_command': 'echo ok'},
    ])
    assert errors == []
    assert [c['timeout_sec'] for c in cases] == [600, None, 1800, None]
    body = s.render_spec_body([{'case_id': 'TC-2', 'title': 'm', 'procedure': 'p', 'expected': 'e',
                                'check': 'manual', 'checker': 'human', 'timeout_sec': 600}], title='t')
    assert 'timeout_sec' not in body
    parsed = s.parse_spec("---\n" + s.CONTRACT_KEY + ": " + str(s.CONTRACT_SPEC) + "\n---\n# t\n\n## "
                          + s.SPEC_SECTION_NAMES[0] + "\n\n### TC-1: a\n- procedure: p\n- expected: e\n"
                          "- check: code\n- run_command: echo ok\n- 시간 제한: abc\n")
    assert [e['code'] for e in parsed['errors']] == ['invalid_timeout']
