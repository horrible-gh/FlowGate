"""The worker mention built from a token record (``build_mention_from_token_rec``).

Moved out of ``service`` unchanged. It calls ``service.build_mention``, so it imports ``service`` and ``service``
exports it on first access (``service.__getattr__``) instead of importing it.
"""
from __future__ import annotations

import json
from typing import Optional

from flowgate.ai.prompt.mention.service import build_mention


def build_mention_from_token_rec(

    token_rec: dict,
    head_type: str,
    head_status: str,
    parent_doc: dict,
    api_base_url: str,
    raw_token: str = "",
    group_recent_docs: Optional[list] = None,
    ref_doc_ids: Optional[list] = None,
    action_scope: str = "new",
    current_review: Optional[dict] = None,
    edit_reason: str = "user_comment",
    locale: str = "ko",
    head_context_doc: Optional[dict] = None,
    first_write: bool = False,
    spec_rewrite: bool = False,
    continuous: bool = False,
    continuous_review_mode: bool = False,
    work_plan_scope: Optional[dict] = None,
    card_locale: Optional[str] = None,
    card_node: Optional[str] = None,
) -> Optional[str]:
    """Generate a worker prompt from token_rec + a document record.

    token_rec fields: project, group_id, scratch_dir
    parent_doc fields: doc_id, type_code, seq, title, module, project_id

    group_id format: {project}-{module}-{group} (example: flowgate-server-0001)
    group_recent_docs: recent document list in the group (up to 5). Accepted for caller compatibility; not rendered.
    ref_doc_ids: canonical ID list of additional reference documents. No additions when None.
    head_context_doc: the predecessor document the current step builds upon.
        When given and distinct from parent_doc, Section 1 'Document information' reflects it
        instead of the sequence-owning parent. parent_doc still drives target_id / prev_doc_id.
        Same fields as parent_doc (doc_id, type_code, seq, title).
    """
    project = token_rec.get("project", "")
    group_id_full = token_rec.get("group_id", "")  # e.g. the earlier change
    scratch_dir = token_rec.get("scratch_dir", "")

    # Split group_id: {project}.{module}.{group}
    parts = group_id_full.split(".", 2) if group_id_full else []
    if len(parts) == 3:
        _proj, module, group = parts
    else:
        module = parent_doc.get("module", "none")
        group = group_id_full

    parent_content_state = None
    if action_scope == "edit":
        from flowgate.flow.graph.ports import card_document_ports
        parent_doc, parent_content_state = card_document_ports.card_edit("mention", parent_doc)

    parent_type = parent_doc.get("type_code", "")
    parent_seq = parent_doc.get("seq", 0)
    # parent_doc_id: short form (e.g. "the requirement") — doc_id in the DB is canonical;
    # derive this value from type+seq
    parent_doc_id = f"{parent_type}{parent_seq:04d}" if parent_seq else parent_doc.get("doc_id", "")
    parent_canonical_doc_id = parent_doc.get("doc_id", "")
    parent_title = parent_doc.get("title", "")
    parent_doc_number = parent_doc_id

    # The response target comes from one rejection_history item, never from a separate
    # document_reviews lookup. An empty dict is intentional: it suppresses the low-level
    # compatibility fallback when history is absent or malformed.
    rejection_target: dict = {}
    raw_history = parent_doc.get("rejection_history")
    if isinstance(raw_history, str):
        try:
            raw_history = json.loads(raw_history)
        except (TypeError, ValueError):
            raw_history = []
    if isinstance(raw_history, list) and raw_history and isinstance(raw_history[-1], dict):
        rejection_target = raw_history[-1]

    # Section 1 override: when a distinct predecessor document is supplied, derive its
    # display fields (type / short doc_number / title). When it is the same object as
    # parent_doc (the first-step fallback), leave the override empty so Section 1 keeps
    # showing the sequence-owning R — which is correct when no prior step has produced a
    # document yet.
    head_doc_type = None
    head_doc_number = None
    head_doc_title = None
    head_canonical_doc_id = None
    if head_context_doc is not None and head_context_doc is not parent_doc:
        hc_type = head_context_doc.get("type_code", "")
        hc_seq = head_context_doc.get("seq", 0)
        head_doc_type = hc_type
        head_doc_number = (
            f"{hc_type}{hc_seq:04d}" if hc_seq else head_context_doc.get("doc_id", "")
        )
        head_doc_title = head_context_doc.get("title", "")
        head_canonical_doc_id = head_context_doc.get("doc_id", "")

    self_check_notice = None
    if (parent_type if action_scope == "edit" else head_type or "").upper() == "TR" and action_scope != "review":
        from flowgate.delivery.report.self_check import quota as quota
        self_check_notice = quota.token_notice(token_rec, locale)
    return build_mention(
        self_check_notice=self_check_notice,
        project=project,
        module=module,
        group=group,
        parent_type=parent_type,
        parent_doc_number=parent_doc_number,
        parent_title=parent_title,
        parent_doc_id=parent_doc_id,
        parent_canonical_doc_id=parent_canonical_doc_id,
        head_type=head_type,
        head_status=head_status,
        scratch_dir=scratch_dir,
        raw_token=raw_token,
        api_base_url=api_base_url,
        group_recent_docs=group_recent_docs,
        group_id=group_id_full,
        ref_doc_ids=ref_doc_ids,
        action_scope=action_scope,
        current_review=current_review,
        rejection_target=rejection_target,
        parent_revision_no=int(parent_doc.get("revision_no") or 0),
        parent_content_state=parent_content_state,
        edit_reason=edit_reason,
        first_write=first_write,
        spec_rewrite=spec_rewrite,
        locale=locale,
        head_doc_type=head_doc_type,
        head_doc_number=head_doc_number,
        head_doc_title=head_doc_title,
        head_canonical_doc_id=head_canonical_doc_id,
        continuous=continuous,
        continuous_review_mode=continuous_review_mode,
        work_plan_scope=work_plan_scope,
        card_token_rec=token_rec,
        card_locale=card_locale,
        card_node=card_node,
    )
