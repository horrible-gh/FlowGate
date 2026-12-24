"""the exceptional verification row on a Graph card.

Reads never reconcile a Graph run, claim a queue slot or change a card state. Terminal
feedback is returned by the action only; the next read hides it. No command/output/path
or token is exposed. A button always names the exact self-check run it was drawn for.
"""
from __future__ import annotations

from datetime import datetime, timezone

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.card.settings import fields, repository
from flowgate.delivery.report.repository import tr_self_check_runs as runs
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.delivery.report.self_check import queue as queue
from flowgate.delivery.report.self_check import service as lifecycle
from flowgate.infra.git.locks import instance_registry

ACTIVE = ('pending', 'running')

_r = tables.tr_self_check_runs.c
_a = tables.graph_node_attempts.c
_g = tables.graph_runs.c


def _now():
    return datetime.now(timezone.utc)


def _time(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _node(flow_id, node_key):
    node = repository.card_node(flow_id, node_key)
    if node is None:
        raise GraphApiError(404, 'node_not_found', {'node_key': node_key})
    return node


def _rows(flow_id=None, node_key=None, run_id=None):
    # The attempt relation, not a caller-supplied queue key/TR, proves card ownership.
    owned = (sa.select(tables.tr_self_check_runs, _a.node_key)
             .select_from(tables.tr_self_check_runs)
             .join(tables.graph_node_attempts, _a.attempt_id == _r.attempt_id)
             .join(tables.graph_runs, sa.and_(_g.run_id == _a.run_id, _g.group_id == _r.group_id)))
    for column, value in ((_r.group_id, flow_id), (_a.node_key, node_key),
                          (_r.self_check_run_id, run_id)):
        if value is not None:
            owned = owned.where(column == value)
    if run_id is None:
        owned = owned.where(_r.status.in_(['queued', 'pending', 'running']))
    return runs.get_store()._fetch_all(owned) or []


def _deadline(row):
    return lifecycle.stop_deadline(row)


def _latest(rows):
    return max(rows, key=lambda r: (_time(r.get('started_at')) or datetime.min.replace(tzinfo=timezone.utc),
                                   r.get('queue_order') or '', r['self_check_run_id']))


def _brief(row, now):
    started = _time(row.get('started_at'))
    deadline = _deadline(row)
    return {'self_check_run_id': row['self_check_run_id'], 'status': row['status'],
            'started_at': row.get('started_at'), 'enqueued_at': row.get('enqueued_at'),
            'finished_at': row.get('finished_at'),
            'show_at': deadline.isoformat() if deadline else None,
            'elapsed_seconds': max(0, int((now - started).total_seconds())) if started else None}


def status(flow_id, node_key, can_read_flow=lambda project_id: False):
    node = _node(flow_id, node_key)
    out = {'flow_id': flow_id, 'node_key': node_key, 'visible': False, 'state': 'hidden',
           'run': None, 'blocker': None, 'actions': [], 'stop_reason': None}
    if fields.card_kind(node.get('node_type'), node.get('doc_type')) != fields.RUN:
        return out
    rows = _rows(flow_id, node_key)
    now = _now()
    executing = [r for r in rows if r['status'] in ACTIVE]
    if executing:
        # A later launch resets the card's display clock, including a restarted run.
        row = _latest(executing)
        deadline = _deadline(row)
        out['run'] = _brief(row, now)
        if deadline is not None and now >= deadline:
            out.update(visible=True, state='stop_failed' if row.get('cancel_requested') else 'overdue',
                       actions=['force_stop', 'mark_ended'] if row.get('cancel_requested') else ['force_stop'],
                       stop_reason=lifecycle.stop_reason(row))
        return out
    waiting = [r for r in rows if r['status'] == 'queued']
    if not waiting:
        return out
    row = max(waiting, key=lambda r: (r.get('queue_order') or '', r['self_check_run_id']))
    out['run'] = _brief(row, now)
    host = instance_registry.node_key()
    cards = {}
    for candidate in _rows():
        if candidate['status'] not in ACTIVE:
            continue
        if host and candidate.get('host_node_key') not in (None, host):
            continue
        key = (candidate['group_id'], candidate['node_key'])
        cards.setdefault(key, []).append(candidate)
    overdue = []
    for candidates in cards.values():
        candidate = _latest(candidates)
        deadline = _deadline(candidate)
        if deadline is not None and now >= deadline:
            overdue.append(candidate)
    if overdue:
        out.update(visible=True, state='waiting', actions=['cancel_waiting'])
        # Do not disclose another project's card identity to an unauthorized reader.
        readable = [r for r in overdue if r['group_id'] == flow_id or can_read_flow(r['project_id'])]
        if readable:
            blocker = min(readable, key=lambda r: _time(r['started_at']))
            card = repository.card_node(blocker['group_id'], blocker['node_key']) or {}
            out['blocker'] = dict(_brief(blocker, now), flow_id=blocker['group_id'],
                                  node_key=blocker['node_key'], label=card.get('label'),
                                  project_id=blocker.get('project_id'))
    return out


def control(flow_id, node_key, run_id, action, actor_user_id=None):
    node = _node(flow_id, node_key)
    if fields.card_kind(node.get('node_type'), node.get('doc_type')) != fields.RUN:
        raise GraphApiError(409, 'selfcheck_not_supported')
    rows = _rows(flow_id, node_key, run_id)
    if not rows:
        raise GraphApiError(404, 'selfcheck_run_not_found')
    row = rows[0]
    if action not in ('force_stop', 'cancel_waiting', 'mark_ended'):
        raise GraphApiError(422, 'selfcheck_invalid_action')
    if action == 'mark_ended':
        deadline = _deadline(row)
        if (not actor_user_id or row['status'] not in ACTIVE or not row.get('cancel_requested')
                or deadline is None or _now() < deadline):
            raise GraphApiError(409, 'selfcheck_mark_ended_not_applicable')
        ended = runs.mark_ended_by_user(row, actor_user_id)
        if ended is None:
            raise GraphApiError(409, 'selfcheck_state_conflict')
        # An operator explicitly accepts unproved process exit. Release both G and W.
        lifecycle.lock_manager.selfcheck_release_recovered(row['project_id'], row['group_id'], run_id)
        if lifecycle._is_queue_run(ended):
            queue.cleanup_snapshot(ended)
        queue.wake()
        lifecycle._emit(ended)
        state = 'stopped'
    elif action == 'cancel_waiting':
        if row['status'] == 'cancelled' and row.get('error_code') == queue.CANCELLED_WAITING:
            ended = row  # safe repeat of the same button
        else:
            ended = queue.cancel_waiting(run_id)
            if ended is None:
                raise GraphApiError(409, 'selfcheck_not_waiting')
        state = 'cancelled'
    else:
        if row['status'] == 'queued':
            raise GraphApiError(409, 'selfcheck_not_running')
        try:
            ended = queue.force_stop(run_id)
        except queue.QueueError as exc:
            raise GraphApiError(409, exc.code) from exc
        state = 'stopped' if ended and ended['status'] in runs.QUEUE_TERMINAL else 'stop_failed'
    return {'flow_id': flow_id, 'node_key': node_key, 'visible': True, 'state': state,
            'run': _brief(dict(ended or row, node_key=row['node_key']), _now()), 'blocker': None,
            'stop_reason': (ended or row).get('stop_reason') or lifecycle.stop_reason(ended or row),
            'actions': ['force_stop', 'mark_ended'] if state == 'stop_failed' else []}
