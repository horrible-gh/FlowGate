"""Batch path preparation for legacy NONE writers. Every target is checked before any mutation."""
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa

from flowgate.flow.card.document_edit.rules import write_gate as gate
from flowgate.infra.db import tables


@contextmanager
def scope(kind, **data):
    paths, trees = [], []
    if kind == 'restore_numbering':
        from flowgate.infra.db.connection import get_store
        renamed = data.get('renames') or {}
        for doc in data['snapshot'].get('documents', []):
            current = get_store()._fetch_one(
                sa.select(tables.documents)
                .where(tables.documents.c.doc_id == renamed.get(doc['doc_id'], doc['doc_id'])))
            if current:
                gate.require_none(current)
            if doc['doc_id'] not in renamed:
                gate.require_none(doc)
            paths.extend(p for p, _ in gate.candidates(doc))
    elif kind == 'copy_storage':
        from flowgate.infra.storage.migration import COPY_SUBDIRS
        source, destination = Path(data['source']), Path(data['destination'])
        for sub in COPY_SUBDIRS:
            directory = source / sub
            if directory.is_dir():
                paths.extend(destination / sub / p.relative_to(directory) for p in directory.rglob('*') if p.is_file())
    else:
        raise ValueError(kind)
    with gate.paths_scope(paths, trees=trees):
        yield


def dispatch(kind, *args, **kwargs):
    return {'scope': scope}[kind](*args, **kwargs)
