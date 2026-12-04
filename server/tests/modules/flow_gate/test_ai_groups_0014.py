"""AI Group CRUD, members, runtime slots and provenance regression tests.

F115: rewritten for the F90-49 model. Groups belong to no project (an administrator's group or a
user's own group); providers are members, and work_executor / reviewer / reworker are runtime
slots bound to members, no longer columns of the group. Ownership and per-owner uniqueness are
covered over HTTP by test_ai_group_owners_f90_49.py; this file keeps the service-level checks.
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import sys
from pathlib import Path

import pytest

os.environ['TESTING'] = '1'
os.environ.setdefault('SECRET_KEY', 'test-secret-key-for-testing-only-32c')
SERVER = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SERVER))


@pytest.fixture
def world(migrated_sqlite_db, monkeypatch):
    from flowgate.infra.db import _SqliteDbAdapter, connection
    from flowgate.ai.groups.repository import ai_groups as repo
    from flowgate.ai.groups import service as svc
    path = migrated_sqlite_db('ai-groups-0014.db')
    store = connection.FlowGateStore()
    store._db = _SqliteDbAdapter(path)
    monkeypatch.setattr(connection, 'STORE', store)
    providers = {'a': {'id': 'a', 'name': 'A'}, 'sys': {'id': 'sys', 'name': 'System'}}
    enabled = {'a', 'sys'}
    monkeypatch.setattr(svc, '_registry_provider', lambda provider_id: providers.get(provider_id))
    monkeypatch.setattr(svc, '_available', lambda user_id=None: {p: providers[p] for p in enabled})
    # No viewer: a server-internal call, which sees and edits the administrator's groups.
    with svc.viewer(None):
        yield svc, repo, store, path, providers, enabled


def _member(group: dict, provider_id: str) -> dict:
    return next(m for m in group['members'] if m['provider_id'] == provider_id)


def test_crud_members_and_runtime_slots(world):
    svc, repo, store, path, providers, enabled = world
    created = svc.create_group({'name': ' Primary ', 'description': 'group'})
    group_id = created['ai_group_id']
    assert (created['name'], created['description']) == ('Primary', 'group')
    assert (created['owner_scope'], created['can_edit']) == ('system', True)
    assert created['members'] == [] and created['status'] == 'empty'
    assert created['runtime_binding'] == {'work_executor': None, 'reviewer': None, 'reworker': None}
    assert 'work_executor_provider_id' not in created
    svc.add_member(group_id, 'a')
    svc.add_member(group_id, 'sys')
    with pytest.raises(svc.AIGroupError) as twice:
        svc.add_member(group_id, 'a')
    assert (twice.value.code, twice.value.status) == ('ai_group_member_exists', 409)
    bound = svc.set_runtime_binding(group_id, {'work_executor_provider_id': 'a', 'reviewer_provider_id': 'sys'})
    assert bound['runtime_binding']['work_executor'] == {
        'provider_id': 'a', 'provider_name': 'A', 'is_available': True, 'status': 'available'}
    assert bound['runtime_binding']['reviewer']['provider_id'] == 'sys'
    assert bound['runtime_binding']['reworker'] is None
    assert bound['status'] == 'ok'
    assert svc.list_groups()['items'][0] == bound
    updated = svc.update_group(group_id, {'name': 'Changed'})
    assert updated['name'] == 'Changed' and updated['description'] == 'group'
    rebound = svc.set_runtime_binding(group_id, {'work_executor_provider_id': 'a', 'reworker_provider_id': 'sys'})
    assert rebound['runtime_binding']['reviewer'] is None
    assert rebound['runtime_binding']['reworker']['provider_id'] == 'sys'
    svc.delete_group(group_id)
    assert repo.get(group_id) is None
    with pytest.raises(svc.AIGroupError) as missing:
        svc.get_group(group_id)
    assert (missing.value.code, missing.value.status) == ('ai_group_not_found', 404)


def test_name_limits_duplicates_and_collision_guard(world, monkeypatch):
    svc, *_ = world
    svc.create_group({'name': 'Ａbc'})
    with pytest.raises(svc.AIGroupError) as duplicate:
        svc.create_group({'name': 'abc'})
    assert (duplicate.value.code, duplicate.value.status) == ('ai_group_name_conflict', 409)
    for name in ('x' * 201, 'ﷺ' * 200):
        with pytest.raises(svc.AIGroupError):
            svc.create_group({'name': name})
    with pytest.raises(svc.AIGroupError):
        svc.create_group({'name': 'Long description', 'description': 'x' * 2001})
    original = svc._name
    monkeypatch.setattr(svc, '_name', lambda name, **_: (name, name, original('abc')[2]))
    with pytest.raises(svc.AIGroupError) as collision:
        svc.create_group({'name': 'different'})
    assert collision.value.code == 'ai_group_hash_collision'


def test_broken_references_and_start_provenance_survive_delete(world):
    svc, repo, store, path, providers, enabled = world
    group_id = svc.create_group({'name': 'Team'})['ai_group_id']
    svc.add_member(group_id, 'a')
    svc.add_member(group_id, 'sys')
    svc.set_runtime_binding(group_id, {'work_executor_provider_id': 'a', 'reviewer_provider_id': 'sys'})
    # A member that stops being runnable stays in the group, shown unavailable, then broken.
    enabled.remove('sys')
    shown = svc.get_group(group_id)
    assert shown['runtime_binding']['reviewer'] == {
        'provider_id': 'sys', 'provider_name': 'System', 'is_available': False, 'status': 'unavailable'}
    assert _member(shown, 'sys')['status'] == 'unavailable' and shown['status'] == 'attention'
    del providers['sys']
    shown = svc.get_group(group_id)
    assert shown['runtime_binding']['reviewer'] == {
        'provider_id': 'sys', 'provider_name': None, 'is_available': False, 'status': 'broken'}
    assert _member(shown, 'sys')['status'] == 'broken'
    svc.validate_start(group_id)
    svc.delete_group(group_id)
    # The run keeps the group id as provenance only: no foreign key ties it to ai_groups.
    with contextlib.closing(sqlite3.connect(path)) as db:
        fks = db.execute("PRAGMA foreign_key_list('ai_invoke_runs')").fetchall()
    assert 'ai_groups' not in {row[2] for row in fks}
    with pytest.raises(svc.AIGroupError) as deleted:
        svc.validate_start(group_id)
    # F90-49: a deleted group and another user's own group answer alike (404).
    assert (deleted.value.code, deleted.value.status) == ('ai_group_not_found', 404)


def test_save_rejects_unavailable_and_requires_executor(world):
    svc, repo, store, path, providers, enabled = world
    group_id = svc.create_group({'name': 'Team'})['ai_group_id']
    svc.add_member(group_id, 'sys')
    enabled.remove('sys')
    with pytest.raises(svc.AIGroupError) as unavailable:
        svc.add_member(group_id, 'sys2')
    assert unavailable.value.code == 'ai_group_provider_not_found'
    providers['gone'] = {'id': 'gone', 'name': 'Gone'}
    with pytest.raises(svc.AIGroupError) as off:
        svc.add_member(group_id, 'gone')
    assert off.value.code == 'ai_group_provider_unavailable'
    with pytest.raises(svc.AIGroupError) as slot_off:
        svc.set_runtime_binding(group_id, {'work_executor_provider_id': 'sys'})
    assert slot_off.value.code == 'ai_group_provider_unavailable'
    svc.add_member(group_id, 'a')
    with pytest.raises(svc.AIGroupError) as required:
        svc.set_runtime_binding(group_id, {'reviewer_provider_id': 'a'})
    assert required.value.code == 'ai_group_work_executor_required'
    with pytest.raises(svc.AIGroupError) as not_member:
        svc.set_runtime_binding(group_id, {'work_executor_provider_id': 'gone'})
    assert not_member.value.code == 'ai_group_binding_not_member'


def test_finished_run_binds_requested_group_without_fk(monkeypatch):
    from flowgate.ai.invoke.repository import ai_invoke_runs
    captured = {}

    class Capture:
        def column_exists(self, table, column):
            return False

        @contextlib.contextmanager
        def transaction(self):
            yield

        def _fetch_one(self, sql, params=None):
            return None

        def insert_isolated(self, sql, params, label):
            captured['sql'] = sql
            captured['params'] = params
            return True
    monkeypatch.setattr(ai_invoke_runs, 'get_store', lambda: Capture())
    row = {'run_id': 'run', 'group_id': 'p.m.g', 'project_id': 'p', 'doc_ref': 'doc',
           'mode': 'continuous', 'requested_ai_group_id': 'deleted-preset',
           'started_at': 't', 'finished_at': 't', 'created_at': 't', 'updated_at': 't'}
    ai_invoke_runs.upsert(row)
    index = ai_invoke_runs._BOUND_COLUMNS.index('requested_ai_group_id')
    assert captured['params'][index] == 'deleted-preset'
    assert 'requested_ai_group_id' in captured['sql']


def test_routes_take_the_signed_in_user_and_ask_the_manage_permission_once(monkeypatch):
    """#48 / F90-49: every route takes the signed-in user; writes are no longer administrator-only
    routes. Whether the user may edit an administrator's group is system.settings.manage (no
    project), asked once per request and handed to the service, which judges every write."""
    from flowgate.ai.groups import routes
    from flowgate.ai.groups import service as svc
    from flowgate.account.identity.auth.middleware import get_current_user
    from flowgate.account.identity.rbac import decorators
    seen = []
    monkeypatch.setattr(decorators, '_has_permission',
                        lambda user, permission, project: seen.append((permission, project)) or False)
    for route in routes.router.routes:
        assert route.dependant.dependencies[0].call is get_current_user
    captured = {}
    routes._call({'user_id': 'u', 'is_admin': False},
                 lambda: captured.update(viewer=svc._viewer.get(), manage=svc._can_manage()))
    assert captured == {'viewer': 'u', 'manage': False}
    assert seen == [('system.settings.manage', None)]


def test_pause_row_preserves_group_and_reworker_snapshot(monkeypatch):
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as paused
    db = sqlite3.connect(':memory:')
    columns = [
        'group_id TEXT PRIMARY KEY', 'doc_ref TEXT', 'mode TEXT', 'paused_by TEXT',
        'paused_at TEXT', 'continuation_target_seq INTEGER', 'docs_target INTEGER',
        'docs_reached INTEGER', 'chain_id TEXT', 'chain_docs_target INTEGER',
        'chain_docs_reached INTEGER', 'stop_kind TEXT', 'stop_code TEXT',
        'stop_run_id TEXT', 'stop_last_message_excerpt TEXT',
        'continuation_base_provider_id TEXT', 'continuation_provider_pinned INTEGER',
        'continuation_provider_overrides TEXT',
        'continuation_work_executor_provider_id TEXT', 'continuation_default_note TEXT',
        'continuation_note_overrides TEXT', 'continuation_instruction_mode TEXT',
        'continuation_auto_approve_item_seqs TEXT', 'continuation_step_timeout_sec INTEGER',
        'continuation_restart_max_attempts INTEGER',
        'continuation_review_count_overrides TEXT', 'continuation_reviewer_overrides TEXT',
        'created_at TEXT', 'updated_at TEXT',
    ]
    db.execute('CREATE TABLE ai_invoke_paused_chains (' + ', '.join(columns) + ')')
    db.execute("INSERT INTO ai_invoke_paused_chains(group_id) VALUES ('legacy')")
    db.executescript((SERVER / 'sql/migrations/sqlite/125_ai_group_pause_roles.sql').read_text())
    assert db.execute('SELECT requested_ai_group_id, continuation_reworker_provider_id '
                      "FROM ai_invoke_paused_chains WHERE group_id='legacy'").fetchone() == (None, None)
    class PauseStore:
        def _execute(self, sql, params):
            db.execute(sql, params)
        def _fetch_one(self, sql, params):
            row = db.execute(sql, params).fetchone()
            return dict(zip([column[0] for column in db.execute(sql, params).description], row)) if row else None
    monkeypatch.setattr(paused, 'get_store', lambda: PauseStore())
    kwargs = dict(group_id='chain', doc_ref='doc', paused_by='user', paused_at='t',
                  continuation_target_seq=2, docs_target=1, docs_reached=0)
    paused.upsert(**kwargs, requested_ai_group_id='aig_deleted',
                  continuation_reworker_provider_id='aip_reworker')
    row = paused.get_by_group('chain')
    assert row['requested_ai_group_id'] == 'aig_deleted'
    assert row['continuation_reworker_provider_id'] == 'aip_reworker'
    paused.upsert(**kwargs, requested_ai_group_id='aig_deleted',
                  continuation_reworker_provider_id='aip_override')
    assert paused.get_by_group('chain')['continuation_reworker_provider_id'] == 'aip_override'
    db.close()
