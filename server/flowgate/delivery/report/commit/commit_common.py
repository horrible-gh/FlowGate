"""Helpers shared by the TR commit, cancel, reapply and read-model code: the short step
code, the commit subject and the group's open conflict session.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.report.commit.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

from typing import Any, Optional

# The modules split out of ``commit.py`` take ``db_docs`` from here, so this import of a
# higher layer stays in one file.
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.gate.merge import review as git_service
from flowgate.shared import commit_style


def doc_code(doc: Optional[dict]) -> str:
    """``{seq:04d}-{TYPE}`` — the plan's short code, assembled from the document of the
    moment. Never stored (seq moves when the workflow is edited, the design K9)."""
    if not doc:
        return ""
    seq = doc.get("seq")
    type_code = (doc.get("type_code") or "").upper()
    if seq is None or not type_code:
        return str(doc.get("doc_id") or "")
    return f"{int(seq):04d}-{type_code}"


def _tr_commit_type(group_id: Optional[str]) -> str:
    """TR source changes use fix/feat even when an R group has no design doc."""
    if not group_id:
        return "chore"
    try:
        # The query returns creation order, as in derive_commit_type(). Only the
        # first B/R root matters here; finalize's design-document rule does not.
        for root in db_docs.get_documents_by_group_id(group_id):
            root_type = (root.get("type_code") or root.get("type") or "").upper()
            if root_type in ("B", "R"):
                return "fix" if root_type == "B" else "feat"
    except Exception:
        # Metadata failure must never fail an approval.
        pass
    return "chore"


def commit_text(doc: dict) -> str:
    """What the commit of the TR says: the whole message when it was received with the project's commit message style,
    as it was written; else :func:`commit_subject`."""
    return _styled_message(doc) or commit_subject(doc)


def _styled_message(doc: dict) -> str:
    return commit_style.fit(doc.get("commit_message")) if commit_style.is_marked(doc) else ""


def commit_subject(doc: dict) -> str:
    """Use an ASCII draft, or a typed fallback identifying the TR and group.

    Conventional drafts are preserved. Other valid drafts receive the TR-only
    root type. Missing, non-ASCII and oversized drafts use a deterministic
    fallback without translation; finalize and chat type rules are unchanged.
    A message received with a commit message style keeps its first line as it is.
    """
    styled = _styled_message(doc)
    if styled:
        return commit_style.subject_of(styled)
    draft = git_service.normalize_subject(doc.get("commit_message"))
    if draft and draft.isascii() and len(draft) <= git_service.COMMIT_SUBJECT_MAX:
        if git_service.is_conventional_subject(draft):
            subject = draft
        else:
            subject = git_service.conventional_subject(
                _tr_commit_type(doc.get("group_id")), draft,
            )
    else:
        code = git_service.normalize_subject(doc_code(doc))
        group_code = git_service.normalize_subject(
            str(doc.get("group_id") or "").rsplit(".", 1)[-1]
        )
        # Malformed legacy metadata must not leak non-ASCII text into Git.
        code = code if code and code.isascii() else "unknown-TR"
        group_code = group_code if group_code and group_code.isascii() else "unknown"
        subject = git_service.TR_FALLBACK_SUBJECT.format(
            commit_type=_tr_commit_type(doc.get("group_id")),
            doc_code=code, group_code=group_code,
        )
    return git_service.normalize_subject(subject)[:git_service.COMMIT_SUBJECT_MAX]


def conflict_session(group_id: str) -> Optional[dict[str, Any]]:
    """This group's open TR conflict session, or None. Thin pass-through by design —
    the screen asks one service for everything about TR commits."""
    return git_service.tr_conflict_session(group_id)
