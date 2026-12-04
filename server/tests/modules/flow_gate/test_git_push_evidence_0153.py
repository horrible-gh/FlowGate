"""persistent push evidence and application ref attribution.

Real sqlite migrations come from 0115; local-path Git repositories deliberately
avoid its Windows file:// capability skip. Reconcile policy is characterized,
including its existing destructive reset, rather than fixed by this work unit.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import pytest

from tests.modules.flow_gate.test_git_integration_0115 import patch_store, tmp_db  # noqa: F401
from flowgate.delivery.gate.merge import review as gs
from flowgate.delivery.gate.merge.branches import merge as branch_merge
from flowgate.infra.git import command, credentials
from flowgate.delivery.gate.publish import branch_merge as branch_merge_publish
from flowgate.workspace.project.repository import projects, groups

PROJECT = 'evidence0153'
LOCAL = 'a' * 40
EXPECTED = 'b' * 40
AT = '2026-11-08T10:00:00+09:00'
RESET_AT = '2026-11-08T10:05:00+09:00'


@pytest.fixture(scope='module', autouse=True)
def project(patch_store):
    projects.create({'project_id': PROJECT, 'project_name': 'Evidence0153'})


@pytest.fixture(autouse=True)
def preserve_gate_passes(monkeypatch):
    """added a preservation gate before every push and every existing reset.
    These the earlier implementation contracts drive those paths with synthetic SHAs and a scripted runner, so
    the gate is passed here (no Git command, no state beyond the preserve_* fields) and
    every the earlier implementation command/state assertion stays exactly as it was. The gate itself is
    proven against real Git in test_git_preserve_ref_0153.py."""
    from flowgate.infra.git import preserve

    def passed(context, status):
        sha = context.get('merge_commit')
        return {'ok': True, 'result': status, 'reason': None,
                'ref': context.get('preserve_ref') or 'refs/flowgate/preserve/1',
                'expected_sha': sha, 'observed_sha': sha, 'parents': [None, None], 'detail': None}
    monkeypatch.setattr(preserve, 'ensure_preserved', lambda repo, mid, context, **kw: passed(context, 'created'))
    monkeypatch.setattr(preserve, 'verify_preserved', lambda repo, context: passed(context, 'verified'))


@pytest.fixture
def session(monkeypatch, project):
    group = PROJECT + '.default.' + uuid.uuid4().hex[:12]
    groups.create({'group_id': group, 'project_id': PROJECT, 'module': 'default', 'title': 'evidence'})
    context = {'review_state': gs.REVIEW_STATE_PENDING, 'merge_commit': LOCAL,
               'expected_remote_head': EXPECTED, 'apply_phase': 'committed_local',
               'approval_attempt_id': 'attempt', 'review_fingerprint': 'fp',
               'snapshot_tree': 'c' * 40, 'keep_existing': {'intent': 'untouched'}}
    gs.db_git.register_worktree(group, PROJECT, group.replace('.', '_'))
    mid = gs.db_git.create_session(group, [], finalize_action='merge', context=context)
    monkeypatch.setattr(gs, 'now_iso', lambda: AT)
    monkeypatch.setattr(gs, 'current_instance_id', lambda: 'inst_A')
    monkeypatch.setattr(gs, '_seconds_from_now_iso', lambda seconds: '2026-11-08T10:10:00+09:00')
    monkeypatch.setattr(gs, 'ensure_origin_matches_config', lambda *args: None)
    return mid, context, gs.db_git.get_session(mid)


def saved(mid):
    return gs.db_git.session_context(gs.db_git.get_session(mid))


def push_result(rc=128, err='connection reset by peer'):
    return subprocess.CompletedProcess(['git', 'push'], rc, '', err)


def publish(session, monkeypatch, result, branch=False, secret=None):
    mid, ctx, row = session
    calls = []
    loads = []
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return result
    monkeypatch.setattr(gs, '_run_git', run)
    monkeypatch.setattr(gs, '_load_secret_for', lambda cfg: loads.append(True) or secret)
    if branch:
        ctx['branch_merge'] = {'push': True}
        out = branch_merge.publish_reviewed(mid, row, PROJECT, Path('.'), {}, 'main', ctx)
    else:
        out = gs._conditionally_push_or_reconcile(row['group_id'], mid, row, PROJECT,
                                                 Path('.'), {}, 'main', ctx)
    assert len(loads) == 1
    return out, calls


@pytest.mark.parametrize('branch', [False, True], ids=['group', 'branch'])
@pytest.mark.parametrize('rc,err,cause', [
    (-1, 'timeout_expired', 'timeout'),
    (128, 'fatal: Authentication failed for host', 'auth'),
    (128, 'Permission denied (publickey).', 'auth'),
    (128, 'connection reset by peer', 'network'),   # a broken connection (flowgate.v02test.0128)
    (128, 'Could not resolve host: example.invalid', 'network'),
    (128, 'HTTP 401', 'unknown'), (128, 'permission denied', 'unknown'),
    (128, '', 'unknown'), (128, 'first\nlast useful\n\n', 'unknown'),
    (128, 'x' * 600, 'unknown'),
], ids=['timeout', 'auth', 'publickey', 'reset', 'dns', 'http', 'permission',
        'empty', 'multiline', 'long'])
def test_push_evidence_is_persisted(session, monkeypatch, branch, rc, err, cause):
    mid, ctx, row = session
    touched = row['touched_at']
    out, calls = publish(session, monkeypatch, push_result(rc, err), branch)
    after = saved(mid)
    auth_hold = not branch and cause == 'auth'
    e = after['last_error']['prior_push_error'] if auth_hold else after['last_error']
    assert set(e) == {'code', 'returncode', 'cause', 'detail', 'local_sha',
                      'expected_remote_head', 'at', 'instance_id'}
    assert e == dict(code='push_remote_unknown', returncode=rc, cause=cause,
                     detail=([line.strip() for line in err.splitlines() if line.strip()] or
                             ['git command failed'])[-1][:300],
                     local_sha=LOCAL, expected_remote_head=EXPECTED, at=AT, instance_id='inst_A')
    assert datetime.fromisoformat(e['at']).utcoffset() is not None
    assert after['review_state'] == gs.REVIEW_STATE_RECONCILING
    assert after['reconciliation_kind'] == (gs.RECONCILE_KIND_AUTH_REQUIRED if auth_hold else 'push_remote_unknown')
    assert after['reconcile_attempt_count'] == 0
    assert after['reconcile_next_at'] == (None if auth_hold else '2026-11-08T10:10:00+09:00')
    assert after['keep_existing'] == ctx['keep_existing']
    assert gs.db_git.get_session(mid)['touched_at'] == touched
    if auth_hold:
        assert out['result']['status'] == 'user_intervention_required'
        assert out['result']['reconciliation_kind'] == gs.RECONCILE_KIND_AUTH_REQUIRED
        assert after['last_error']['cause'] == 'auth'
        assert after['first_push_error'] == {k: e[k] for k in ('code', 'cause', 'returncode', 'detail', 'at', 'instance_id')}
    else:
        assert out['result'] == dict(status='reconciling', review_state=gs.REVIEW_STATE_RECONCILING,
                                     reconciliation_kind='push_remote_unknown')
    assert len(calls) == 1 and calls[0][0][0] == 'push'
    lease = ('refs/heads/main:' if branch else 'main:') + EXPECTED
    assert calls[0][0][1] == '--force-with-lease=' + lease
    json.dumps(after)


def test_empty_lease_and_unregistered_instance(session, monkeypatch):
    mid, ctx, row = session
    ctx['expected_remote_head'] = ''
    monkeypatch.setattr(gs, 'current_instance_id', lambda: None)
    _, calls = publish(session, monkeypatch, push_result())
    assert saved(mid)['last_error']['expected_remote_head'] is None
    assert saved(mid)['last_error']['instance_id'] is None
    assert '--force-with-lease=main' in calls[0][0]


SECRET = 'configured:/ credential+value'
PAT = 'ghp_' + 'Z' * 36
SECRETS = [SECRET, quote(SECRET, safe=''), quote_plus(SECRET, safe=''),
           'url-user', 'url-password', 'url-only-token', 'bearer-value123',
           'YmFzaWM6dmFsdWU=', 'query-value123', PAT]
LEAKS = [SECRET, quote(SECRET, safe=''), quote_plus(SECRET, safe=''),
         'https://url-user:url-password@example.invalid/x',
         'https://url-only-token@example.invalid/x',
         'Authorization: Bearer bearer-value123',
         'Proxy-Authorization: Basic YmFzaWM6dmFsdWU=',
         'https://example.invalid/x?access_token=query-value123&ok=1', PAT]


@pytest.mark.parametrize('leak', LEAKS + ['\n'.join(LEAKS)],
    ids=['configured', 'encoded', 'encoded-plus', 'url-userinfo', 'url-token',
         'bearer', 'basic', 'query-token', 'pat', 'multiline'])
@pytest.mark.parametrize('branch', [False, True])
def test_secrets_never_reach_context_or_output(session, monkeypatch, caplog, leak, branch):
    mid, ctx, row = session
    events = []
    monkeypatch.setattr(gs, '_emit', lambda *args: events.append(args))
    # Put credentials across the 300-character boundary: masking must precede slicing.
    err = 'earlier diagnostic\n' + 'x' * 290 + leak + ' tail\n\n'
    out, _ = publish(session, monkeypatch, push_result(err=err), branch, SECRET)
    raw = gs.db_git.get_session(mid)['context']
    exposed = json.dumps(out) + raw + json.dumps(saved(mid)) + caplog.text + json.dumps(events)
    for value in SECRETS:
        assert value not in exposed
    assert 'configured' not in exposed
    assert len(saved(mid)['last_error']['detail']) <= 300


@pytest.mark.parametrize('err,cause,secret', [
    ('Authentication failed', 'auth', 'Authentication failed'),
    ('Could not resolve host', 'network', 'Could not resolve host'),
    ('cannot lock ref refs/heads/main', 'ref_lock', 'cannot lock ref'),
    ('timeout_expired', 'timeout', 'timeout_expired'),
    ('unexpected server reply', 'unknown', SECRET),
], ids=['auth-overlap', 'network-overlap', 'ref-lock-overlap', 'timeout-overlap', 'unknown'])
def test_runner_classifies_raw_then_scrubs(session, monkeypatch, tmp_path, caplog, err, cause, secret):
    mid, ctx, row = session
    calls = []
    rc = -1 if cause == 'timeout' else 128
    pattern_output = '\n'.join(LEAKS[3:] + [secret, quote(secret, safe='')])
    raw = pattern_output + '\n' + err
    # Keep timeout's exact diagnostic sentinel for its conservative classifier.
    raw_err = err if cause == 'timeout' else raw
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, rc, pattern_output, raw_err)
    monkeypatch.setattr(command.subprocess, 'run', run)
    monkeypatch.setattr(command, '_write_askpass', lambda: (tmp_path / 'askpass', None))
    proc = command._run_git(['push', 'origin', 'main'], secret=secret)
    assert proc.cause == cause
    assert command.git_failure_details(proc, 'push')['cause'] == cause
    gs._enter_reconciling(mid, ctx, 'push_remote_unknown', proc, schedule_retry=True,
                          expected_remote_head=EXPECTED, secret=SECRET)
    assert saved(mid)['last_error']['cause'] == cause
    exposed = proc.stdout + proc.stderr + repr(proc) + gs.db_git.get_session(mid)['context'] + caplog.text
    # The explicitly configured value and pattern-based credentials are both removed.
    assert secret not in exposed
    for value in SECRETS:
        assert value not in exposed
    # flowgate.v02test.0128: a remote command is retried by _run_git unless it would fail again (auth).
    assert len(calls) == (1 if cause == 'auth' else 3)


def test_scrub_full_text_overlap_encoded_and_bounded_gate_contract():
    from flowgate.delivery.gate.decisions.publish.redact import scrub
    assert credentials._scrub(None, '', None) == ''
    assert credentials._scrub('long-secret short', 'short', 'long-secret') == '*** ***'
    assert credentials._scrub('abcdef', 'abc', 'abcdef') == '***'
    assert credentials._scrub(PAT, PAT[:20]) == '***'
    assert credentials._scrub(quote(SECRET, safe='').lower(), SECRET) == '***'
    assert len(credentials._scrub('x' * 1000)) == 1000
    assert len(scrub('x' * 1000)) == 300


@pytest.mark.parametrize('expired_budget', [False, True])
def test_runner_timeout_preserves_classification_and_budget(monkeypatch, tmp_path, expired_budget):
    calls = []
    def timeout(args, **kwargs):
        calls.append((args, kwargs))
        raise subprocess.TimeoutExpired(args, 1)
    monkeypatch.setattr(command.subprocess, 'run', timeout)
    monkeypatch.setattr(command, '_write_askpass', lambda: (tmp_path / 'askpass', None))
    with command.git_budget(0 if expired_budget else 30):
        proc = command._run_git(['push', 'origin', 'main'], secret='timeout_expired')
    assert proc.returncode == -1 and proc.cause == 'timeout'
    assert proc.stderr == '***'
    assert len(calls) == (0 if expired_budget else 3)   # retried within the budget (flowgate.v02test.0128)


@pytest.mark.parametrize('required', [False, True])
@pytest.mark.parametrize('rc', [0, 128])
def test_reviewed_local_target_helper_audits_session(session, monkeypatch, tmp_path, required, rc):
    mid, ctx, row = session
    monkeypatch.setattr(gs, '_base_root_of', lambda project: tmp_path)
    calls = []
    monkeypatch.setattr(gs, '_run_git', lambda args, **kw: calls.append(args) or push_result(rc, ''))
    result = branch_merge._apply_local_target(PROJECT, {'target_is_base': True}, tmp_path,
        LOCAL, required=required, merge_id=mid, context=ctx)
    assert result is (True if rc == 0 else (False if required else None))
    assert calls == [['merge', '--ff-only', LOCAL]]
    assert saved(mid)['ref_operations'][-1]['reason'] == 'apply_local_target'
    assert saved(mid)['ref_operations'][-1]['returncode'] == rc


def reconcile_setup(session, monkeypatch, tmp_path, observed):
    mid, ctx, row = session
    publish(session, monkeypatch, push_result())
    monkeypatch.setattr(gs, 'now_iso', lambda: RESET_AT)
    monkeypatch.setattr(gs, 'current_instance_id', lambda: 'inst_B')
    monkeypatch.setattr(branch_merge_publish, 'session_lock', lambda *a, **kw: (None, None))
    monkeypatch.setattr(branch_merge_publish, 'session_unlock', lambda *a: None)
    monkeypatch.setattr(gs.merge_target, 'resolve_session_target',
                        lambda row: SimpleNamespace(root=tmp_path, target_branch='main'))
    probes = []
    # reconcile reads the remote through the detailed variant (patch target only).
    monkeypatch.setattr(gs, '_query_remote_ref_detail', lambda *a: probes.append(a) or {
        'sha': observed, 'cause': None if observed else 'network',
        'returncode': 0 if observed else 128, 'detail': None, 'stderr': ''})
    monkeypatch.setattr(gs, 'PUSH_RECONCILE_DELAYS_SEC', [0, 0, 0])
    monkeypatch.setattr(gs, '_emit', lambda *a: None)
    return probes


def scripted_checkout(cmds, push_code, fetched):
    """a scripted checkout for the synthetic SHAs — HEAD is LOCAL, no merge in
    progress, clean, FETCH_HEAD is ``fetched`` and neither SHA is its ancestor."""
    def run(args, **kw):
        cmds.append(args)
        if args == ['rev-parse', '--verify', '--quiet', 'HEAD']:
            return subprocess.CompletedProcess(args, 0, LOCAL + '\n', '')
        if args[:3] == ['rev-parse', '-q', '--verify']:
            return subprocess.CompletedProcess(args, 1, '', '')
        if args[:3] == ['rev-parse', '--verify', '--quiet'] and args[3].startswith('FETCH_HEAD'):
            return subprocess.CompletedProcess(args, 0, (fetched or '') + '\n', '')
        if args[0] == 'merge-base':
            return subprocess.CompletedProcess(args, 1, '', '')
        if args[0] == 'push':
            return push_result(push_code, '')
        return subprocess.CompletedProcess(args, 0, '', '')
    return run


@pytest.mark.parametrize('observed,status,pushes,probes_expected', [
    (LOCAL, 'merged', 0, 1), (EXPECTED, None, 1, 1),
    ('d' * 40, 'manual_reconciliation_needed', 0, 1),
    (None, 'retry_scheduled', 0, 3),
])
@pytest.mark.parametrize('push_code', [0, 128])
def test_reconcile_contract_and_cross_instance_audit(session, monkeypatch, tmp_path,
                                                    observed, status, pushes, probes_expected, push_code):
    # the remote-unchanged branch re-pushes the same commit (no reset); a
    # third SHA confirmed by fetch with neither the commit nor the lease in it is a
    # rewritten remote. The time/instance attribution of every record is unchanged.
    mid, ctx, row = session
    probes = reconcile_setup(session, monkeypatch, tmp_path, observed)
    before = saved(mid)
    cmds = []
    monkeypatch.setattr(gs, '_run_git', scripted_checkout(cmds, push_code, observed))
    def complete(group, mid, project, context, *, pushed):
        gs.db_git.set_session_context(mid, context)
        return {'ok': True, 'result': {'status': 'merged'}}
    monkeypatch.setattr(gs, '_complete_merge_review', complete)
    out = gs.reconcile_push_session(mid, trigger='server_startup')
    after = saved(mid)
    if status is None:
        status = 'merged' if push_code == 0 else 'retry_scheduled'
    assert out['result']['status'] == status
    assert len(probes) == probes_expected
    assert [c for c in cmds if c[0] == 'reset'] == []
    assert [c for c in cmds if c[0] == 'push'] == [
        ['push', f'--force-with-lease=refs/heads/main:{EXPECTED}', 'origin', f'{LOCAL}:refs/heads/main']
    ] * pushes
    assert after['reconcile_attempt_count'] == 1
    if pushes and push_code != 0:
        # result unknown again: the the earlier implementation shape, now attributed to this instance and stage
        assert after['last_error'] == dict(code='push_remote_unknown', returncode=push_code,
            cause='unknown', detail='git command failed', local_sha=LOCAL,
            expected_remote_head=EXPECTED, at=RESET_AT, instance_id='inst_B',
            stage='reconcile_repush')
    elif observed == 'd' * 40:
        assert after['last_error']['code'] == 'remote_rewritten'
        assert after['last_error']['prior_push_error'] == before['last_error']
        assert (after['last_error']['at'], after['last_error']['instance_id']) == (RESET_AT, 'inst_B')
    else:
        assert after['last_error'] == before['last_error']
        assert after['last_error']['instance_id'] == 'inst_A'
        assert after['last_error']['local_sha'] == LOCAL
    if pushes:
        assert after['ref_operations'][-1] == dict(operation='push', reason='reconcile_repush',
            at=RESET_AT, instance_id='inst_B', returncode=push_code, status='completed')
        assert after['merge_commit'] == LOCAL and after['approval_attempt_id'] == 'attempt'
        assert after['review_state'] != gs.REVIEW_STATE_PENDING
    elif observed == 'd' * 40:
        assert after['reconciliation_kind'] == 'push_remote_third'
        assert after['reconcile_next_at'] is None
    elif observed is None:
        assert after['merge_commit'] == LOCAL
        assert after['reconcile_next_at'] == '2026-11-08T10:10:00+09:00'


def test_ref_audit_bounds_and_exception_has_no_fabricated_code(session, monkeypatch):
    mid, ctx, row = session
    ctx['ref_operations'] = [dict(operation='old', reason=str(n)) for n in range(25)]
    monkeypatch.setattr(gs, '_run_git', lambda *a, **kw: push_result(129))
    gs._run_session_git(mid, ctx, 'reset', 'test_failure', ['reset', '--hard', 'ORIG_HEAD'])
    assert len(saved(mid)['ref_operations']) == 20
    assert saved(mid)['ref_operations'][0]['reason'] == '6'
    assert saved(mid)['ref_operations'][-1]['returncode'] == 129
    def fail(*a, **kw):
        raise RuntimeError('failed before a subprocess result')
    monkeypatch.setattr(gs, '_run_git', fail)
    with pytest.raises(RuntimeError):
        gs._run_session_git(mid, ctx, 'merge', 'test_exception', ['merge', '--abort'])
    e = saved(mid)['ref_operations'][-1]
    assert e['returncode'] is None and e['status'] == 'exception'


def test_success_and_merge_only_contract(session, monkeypatch):
    mid, ctx, row = session
    completed = []
    monkeypatch.setattr(gs, '_complete_merge_review', lambda *a, **kw: completed.append(kw) or {'ok': True})
    _, calls = publish(session, monkeypatch, push_result(0, ''))
    assert len(calls) == 1 and completed == [{'pushed': True}]
    assert 'last_error' not in saved(mid)
    row['finalize_action'] = 'merge_only'
    calls.clear()
    gs._conditionally_push_or_reconcile(row['group_id'], mid, row, PROJECT, Path('.'), {}, 'main', ctx)
    assert calls == [] and completed[-1] == {'pushed': False}


@pytest.mark.parametrize('branch', [False, True])
def test_rejected_preserves_rereview_commands_and_audits(session, monkeypatch, branch):
    mid, ctx, row = session
    calls = []
    def run(args, **kw):
        calls.append(args)
        return push_result(1, '[rejected] stale info') if args[0] == 'push' else push_result(0, '')
    monkeypatch.setattr(gs, '_run_git', run)
    monkeypatch.setattr(gs, '_load_secret_for', lambda cfg: '')
    monkeypatch.setattr(gs, '_merge_in_progress', lambda root: True)
    monkeypatch.setattr(gs, '_unmerged_paths', lambda root: [])
    monkeypatch.setattr(gs, '_freeze_commit_candidate', lambda *a: {'review_fingerprint': 'new', 'changes': []})
    if branch:
        ctx['branch_merge'] = {'push': True}
        out = branch_merge.publish_reviewed(mid, row, PROJECT, Path('.'), {}, 'main', ctx)
    else:
        out = gs._conditionally_push_or_reconcile(row['group_id'], mid, row, PROJECT, Path('.'), {}, 'main', ctx)
    after = saved(mid)
    if not branch:
        assert out['result']['status'] == 'reconciling'
        assert after['merge_commit'] == LOCAL and after['approval_attempt_id'] == ctx['approval_attempt_id']
        assert after['first_push_error']['returncode'] == 1
        assert [c[0] for c in calls] == ['push']
        assert [e['operation'] for e in after['ref_operations']] == ['push']
        return
    assert out['result']['status'] == 're_review'
    assert after['last_error'] == {'code': 'push_rejected'}
    assert [c[0] for c in calls[:4]] == ['push', 'reset', 'fetch', 'merge']
    assert len(calls) == 5
    assert [e['operation'] for e in after['ref_operations']] == ['push', 'reset', 'fetch', 'merge', 'merge']
    assert after['ref_operations'][1]['reason'] == 'push_rejected'


def approve_setup(session, monkeypatch, tmp_path):
    mid, ctx, row = session
    monkeypatch.setattr(gs, '_review_session_of_owner', lambda *a: gs.db_git.get_session(mid))
    monkeypatch.setattr(branch_merge_publish, 'session_lock', lambda *a, **kw: (None, None))
    monkeypatch.setattr(branch_merge_publish, 'session_unlock', lambda *a: None)
    monkeypatch.setattr(gs.merge_target, 'resolve_session_target',
                        lambda row: SimpleNamespace(root=tmp_path, target_branch='main'))
    monkeypatch.setattr(gs, '_live_candidate_matches_snapshot', lambda *a: True)
    monkeypatch.setattr(gs, '_validate_review_changed_paths', lambda *a, **kw: [])
    monkeypatch.setattr(gs, '_rev_parse', lambda root, ref: ctx['snapshot_tree'] if ref == 'HEAD^{tree}' else LOCAL)
    # This fixture now represents a genuinely uncommitted review candidate.
    # Keeping the synthetic post-commit SHA would correctly require recovery.
    ctx['approval_attempt_id'] = None
    ctx['merge_commit'] = None
    ctx['apply_phase'] = None
    gs.db_git.set_session_context(mid, ctx)


def test_push_exception_stays_separate(session, monkeypatch, tmp_path):
    mid, ctx, row = session
    approve_setup(session, monkeypatch, tmp_path)
    calls = []
    def run(args, **kw):
        calls.append(args)
        if 'commit' in args:
            return push_result(0, '')
        raise RuntimeError('unexpected push exception')
    monkeypatch.setattr(gs, '_run_git', run)
    out = gs.approve_merge_review(row['group_id'], mid, attempt_id='new', review_fingerprint='fp', authority='human')
    assert out['result']['status'] == 'reconciling'
    after = saved(mid)
    assert after['last_error'] == dict(code='push_exception', detail='unexpected_error')
    assert after['merge_commit'] == LOCAL
    assert after['ref_operations'][0]['operation'] == 'commit'
    assert len(calls) == 2


@pytest.mark.parametrize('reset_code', [0, 128])
def test_tree_mismatch_preserves_candidate_without_reset(session, monkeypatch, tmp_path, reset_code):
    mid, ctx, row = session
    approve_setup(session, monkeypatch, tmp_path)
    ctx['base_head'] = EXPECTED
    gs.db_git.set_session_context(mid, ctx)
    monkeypatch.setattr(gs, '_rev_parse', lambda root, ref: 'd' * 40 if ref == 'HEAD^{tree}' else EXPECTED)
    calls = []
    monkeypatch.setattr(gs, '_run_git', lambda args, **kw: calls.append(args) or push_result(reset_code if args[0] == 'reset' else 0))
    out = gs.approve_merge_review(row['group_id'], mid, attempt_id='new', review_fingerprint='fp', authority='human')
    after = saved(mid)
    assert after['ref_operations'][-1]['reason'] == 'approve_merge_review'
    assert after['ref_operations'][-1]['returncode'] == 0
    assert all('reset' not in cmd and 'push' not in cmd for cmd in calls)
    assert after['merge_commit'] == EXPECTED and after['approval_attempt_id'] == 'new'
    assert after['last_error']['code'] == 'commit_tree_mismatch'
    assert out['result']['status'] == 'user_intervention_required'
    assert after['reconciliation_kind'] == gs.RECONCILE_KIND_LOCAL_STATE_MISMATCH


def git(args, cwd=None):
    proc = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=30)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


@pytest.mark.skipif(shutil.which('git') is None, reason='git binary unavailable')
def test_real_local_reset_reflog_identity_and_cross_instance_evidence(session, monkeypatch, tmp_path):
    mid, ctx, row = session
    repo, bare = tmp_path / 'work', tmp_path / 'origin.git'
    git(['init', '--bare', '-b', 'main', str(bare)])
    git(['init', '-b', 'main', str(repo)])
    git(['config', 'user.name', 'merge'], repo)
    git(['config', 'user.email', 'merge@local'], repo)
    f = repo / 'file.txt'
    f.write_text('before\n', encoding='utf-8')
    git(['add', '.'], repo)
    git(['commit', '-m', 'before'], repo)
    before = git(['rev-parse', 'HEAD'], repo)
    git(['remote', 'add', 'origin', str(bare)], repo)
    git(['push', 'origin', 'main'], repo)
    f.write_text('after\n', encoding='utf-8')
    git(['commit', '-am', 'after'], repo)
    local = git(['rev-parse', 'HEAD'], repo)
    git(['update-ref', 'ORIG_HEAD', before], repo)
    ctx.update(merge_commit=local, expected_remote_head=before)
    gs.db_git.set_session_context(mid, ctx)
    real_run = gs._run_git
    probes = reconcile_setup(session, monkeypatch, repo, before)
    monkeypatch.setattr(gs, '_run_git', real_run)
    monkeypatch.setattr(gs, '_complete_merge_review', lambda group, mid_, project, context, *, pushed: (
        gs.db_git.set_session_context(mid_, context) or {'ok': True, 'result': {'status': 'merged'}}))
    monkeypatch.setenv('GIT_COMMITTER_NAME', 'operator')
    monkeypatch.setenv('GIT_COMMITTER_EMAIL', 'operator@example.invalid')
    out = gs.reconcile_push_session(mid, trigger='server_startup')
    # the unchanged remote gets the same commit re-pushed (no reset); the
    # local ref moves it makes (the remote-tracking ref) still carry FlowGate's identity.
    assert out['result']['status'] == 'merged'
    assert git(['rev-parse', 'HEAD'], repo) == local
    assert git(['rev-parse', 'main'], bare) == local
    assert git(['reflog', 'show', '-1', '--format=%gn <%ge>|%gs', 'refs/remotes/origin/main'], repo) == (
        'FlowGate <flowgate@localhost>|update by push')
    after = saved(mid)
    assert after['last_error']['local_sha'] == local
    assert after['last_error']['instance_id'] == 'inst_A'
    assert after['ref_operations'][-1]['instance_id'] == 'inst_B'
    assert after['ref_operations'][-1]['returncode'] == 0
    assert os.environ['GIT_COMMITTER_NAME'] == 'operator'
    assert git(['config', 'user.name'], repo) == 'merge'
    # Extra env also cannot reassign the app committer; project authors are preserved.
    proc = command._run_git([*gs._GIT_IDENT, 'commit', '--allow-empty', '-m', 'author'], cwd=repo,
        author_env={'GIT_AUTHOR_NAME': 'Project Author', 'GIT_AUTHOR_EMAIL': 'author@example.invalid'},
        extra_env={'GIT_COMMITTER_NAME': 'another', 'GIT_COMMITTER_EMAIL': 'another@example.invalid'})
    assert proc.returncode == 0
    assert git(['show', '-s', '--format=%an <%ae>|%cn <%ce>'], repo) == (
        'Project Author <author@example.invalid>|FlowGate <flowgate@localhost>')
    proc = command._run_git(['update-ref', '-m', 'audit', 'refs/heads/audited', 'HEAD'], cwd=repo)
    assert proc.returncode == 0
    assert git(['reflog', 'show', '-1', '--format=%gn <%ge>', 'refs/heads/audited'], repo) == (
        'FlowGate <flowgate@localhost>')
