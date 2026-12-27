"""append-only invalidation/carry evidence, linked to the durable Git/DB journal."""
import json

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.flow.card.settings.review.report_baseline import fingerprint

TABLE = 'graph_document_recovery_items'

_i = tables.graph_document_recovery_items.c
_a = tables.graph_node_attempts.c


def available():
    return get_store().table_exists(TABLE)


def generation(flow_id, node_key=None):
    if not available():
        return 0
    latest = sa.select(sa.func.max(_i.generation).label('n')).where(_i.group_id == flow_id)
    if node_key is not None:
        latest = latest.where(_i.node_key == node_key)
    return int((get_store()._fetch_one(latest) or {}).get('n') or 0)


def append(plan, key, kind, item_id, disposition, detail):
    get_store()._execute(sa.insert(tables.graph_document_recovery_items).values(
        operation_id=plan['operation_id'], group_id=plan['group_id'], node_key=key, generation=plan['generation'],
        item_kind=kind, item_id=str(item_id), disposition=disposition,
        detail_json=json.dumps({**detail, 'decision_id': plan.get('decision_id')}, ensure_ascii=False),
        created_at=now_iso()))


def document(flow_id, key, doc_id):
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(tables.graph_document_recovery_items)
        .where(_i.group_id == flow_id, _i.node_key == key, _i.item_kind == 'document', _i.item_id == doc_id)
        .order_by(_i.generation.desc()).limit(1))
    return {**row, 'detail': json.loads(row['detail_json'])} if row else None


def recoverable(flow_id, key, doc):
    """A human may explicitly decide a current line again; old worker tokens remain fenced."""
    row = document(flow_id, key, doc['doc_id'])
    if not row:
        return False
    from flowgate.flow.graph.store import run_store
    owner = run_store.registered_document_attempt(flow_id, doc['doc_id'])
    if owner:
        # SQLite admits a NULL key and ``== None`` would match it: a missing value matches no row.
        owned = sa.null() if owner['attempt_id'] is None else _a.attempt_id == owner['attempt_id']
        attempt = get_store()._fetch_one(sa.select(_a.status, _a.invalidated_reason).where(owned))
        if attempt and attempt['status']=='invalidated' and not _kept_author(
                flow_id, key, doc['doc_id'], attempt['invalidated_reason'] or '', row['operation_id']):
            return False
    return True


def _kept_author(flow_id, key, doc_id, reason, operation_id):
    """The attempt that wrote the document ended in a way that leaves the document the card's -- this rejection
    itself, an earlier report rejection that preserved the same document, or a replacement that keeps its documents
    (``run_store.KEPT_DOCUMENT_REASONS``: a report's test run again, an approved instruction taken as it is). The
    attempt a report rejection ends often never wrote the scenario: it took the approved one an earlier attempt wrote,
    and the preserved scenario was then written and reviewed again before the test ran."""
    from flowgate.flow.graph.store import run_store
    if reason == 'document_rejected:' + operation_id or reason in run_store.KEPT_DOCUMENT_REASONS:
        return True
    if not reason.startswith('document_rejected:'):
        return False
    earlier = get_store()._fetch_one(
        sa.select(_i.disposition)
        .where(_i.group_id == flow_id, _i.node_key == key, _i.item_kind == 'document', _i.item_id == doc_id,
               _i.operation_id == reason[len('document_rejected:'):])
        .order_by(_i.generation.desc()).limit(1))
    return bool(earlier and earlier['disposition'] == 'preserved')


def carried(flow_id, key, doc):
    row = document(flow_id, key, doc['doc_id']) if doc else None
    if not row or not recoverable(flow_id, key, doc) or doc.get('doc_review_status') not in ('approved', 'wf_done'):
        return False
    detail = row['detail']
    if row['disposition'] == 'preserved' and detail['mark'] == fingerprint(doc):
        return True
    # A later explicit human decision may reuse the line, never an old approval.
    from flowgate.flow.card.documents import decision_repository
    latest = decision_repository.latest(flow_id, key, detail['slot'])
    return bool(latest and latest['decision_version'] > detail['decision_version']
                and latest['action'] == 'approve'
                and json.loads(latest['document_mark_json']) == fingerprint(doc))


def waiting(flow_id):
    if not available():
        return frozenset()
    rows = get_store()._fetch_all(
        f"SELECT n.node_key FROM {TABLE} n WHERE n.group_id=? AND n.item_kind='node' "
        f"AND NOT EXISTS (SELECT 1 FROM {TABLE} c WHERE c.operation_id=n.operation_id "
        "AND c.node_key=n.node_key AND c.item_kind='command')", [flow_id])
    return frozenset(r['node_key'] for r in rows)


def release_for_command(flow_id):
    if not available():
        return
    rows = get_store()._fetch_all(
        f"SELECT n.* FROM {TABLE} n WHERE n.group_id=? AND n.item_kind='node' "
        f"AND NOT EXISTS (SELECT 1 FROM {TABLE} c WHERE c.operation_id=n.operation_id "
        "AND c.node_key=n.node_key AND c.item_kind='command')", [flow_id])
    for r in rows:
        append(r, r['node_key'], 'command', r['node_key'], 'released', {'cause': 'explicit_command'})


def without_carried(flow_id, key, ids):
    from flowgate.workspace.document.repository import documents
    return {doc_id for doc_id in ids if not carried(flow_id, key, documents.get_by_id(doc_id))}
