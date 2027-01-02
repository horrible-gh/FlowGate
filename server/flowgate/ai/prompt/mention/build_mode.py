"""First stage of ``build_mention``: the run mode and the current review this mention answers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from flowgate.ai.prompt.mention.section_helpers import _api_base
from flowgate.ai.prompt.mention.review_rows import resolve_current_review_and_row_id


@dataclass(frozen=True)
class MentionMode:
    """Values every later stage reads. ``current_review`` and ``review_row_id`` come from one query."""

    next_type_value: str
    base: str
    is_edit: bool
    redo: bool
    first_work: bool
    review_continuous: bool
    current_review: Optional[dict]
    review_row_id: Optional[int]
    snapshot_identity: Optional[str]
    scope_type: str


def _resolve_mode(
    *,
    head_type: str,
    head_status: str,
    api_base_url: str,
    action_scope: str,
    redo: bool,
    first_write: bool,
    spec_rewrite: bool,
    edit_reason: str,
    parent_type: str,
    continuous: bool,
    continuous_review_mode: bool,
    current_review: Optional[dict],
    parent_canonical_doc_id: str,
    parent_doc_id: str,
    parent_revision_no: int,
    parent_content_state: Optional[str],
) -> MentionMode:
    if not head_type:
        next_type_value = "<Sequence undecided>"
    elif head_status != "pending":
        next_type_value = f"<In progress: {head_type}>"
    else:
        next_type_value = head_type

    base = _api_base(api_base_url)

    is_edit = action_scope == "edit"
    redo = redo and is_edit and not first_write and edit_reason != "rejected"
    first_work = is_edit and first_write and not spec_rewrite and str(parent_type or "").upper() == "TR"
    # Review phase: a continuous run with AI review mode
    # ON is the pre-flight Q-registration phase, not "go". All "create the next document"
    # guidance (the new-document section) is removed so the worker only registers Qs.
    review_continuous = continuous and continuous_review_mode and not is_edit

    # Pair what this mention PRINTS about the current review with the row id it answers, from
    # ONE query — before the printing block below, so both that
    # block and the artifact template's review_id use the same resolved content. Only for the
    # rejection-rework path: a normal edit answers no rejection and must not even look.
    review_row_id = None
    if is_edit and edit_reason == "rejected" and current_review:
        resolved_review, review_row_id = resolve_current_review_and_row_id(
            current_review, parent_canonical_doc_id or parent_doc_id, parent_revision_no
        )
        if resolved_review is not None:
            current_review = resolved_review

    if is_edit and parent_content_state is not None:
        snapshot_identity = (f"doc_id={parent_canonical_doc_id or parent_doc_id}, "
                             f"revision_no={parent_revision_no}, content_state={parent_content_state}")
    else:
        snapshot_identity = None

    scope_type = parent_type if is_edit else head_type
    return MentionMode(
        next_type_value=next_type_value, base=base, is_edit=is_edit, redo=redo, first_work=first_work,
        review_continuous=review_continuous, current_review=current_review, review_row_id=review_row_id,
        snapshot_identity=snapshot_identity, scope_type=scope_type,
    )
