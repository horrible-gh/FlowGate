"""Batch path preparation for legacy NONE writers. Every target is checked before any mutation."""
from contextlib import contextmanager
from pathlib import Path
from flowgate.flow.card.document_edit.rules import write_gate as gate


@contextmanager
def scope(kind, **data):
    paths, trees = [], []
    if kind == 'legacy_apply':
        from flowgate.workspace.document.inbox import legacy_service as old
        filename = data['filename']
        actual = old._resolve_duplicate_filename(filename)
        paths.extend((Path(old.db.INBOX_DIR)/filename, Path(old.db.INBOX_DIR)/actual,
                      Path(old.db.PROCESSED_DIR)/actual, Path(old.db.ACCEPT_DIR)/actual,
                      Path(old.db.ERROR_DIR)/filename, Path(old.db.ERROR_DIR)/('_error_'+filename),
                      Path(old.db.CONFLICT_DIR)/filename, Path(old.db.CONFLICT_DIR)/('_conflict_'+filename)))
    elif kind == 'restore_numbering':
        from flowgate.infra.db.connection import get_store
        renamed = data.get('renames') or {}
        for doc in data['snapshot'].get('documents', []):
            current = get_store()._fetch_one(
                'SELECT * FROM documents WHERE doc_id = ?', [renamed.get(doc['doc_id'], doc['doc_id'])])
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
