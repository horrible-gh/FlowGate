"""``build_mention`` stages for the scratch, question and policy guides, the template and the source tools."""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.prompt.mention.section_helpers import _include_remote_source_crud, _remote_source_crud_section, _section
from flowgate.ai.prompt.mention.question_guides import (
    _clarification_guide_body, _continuous_guide_body, _continuous_review_guide_body, _question_precheck,
)
from flowgate.ai.prompt.mention.build_context import _point_at_inline_policy, _user_policy
from flowgate.ai.prompt.mention.build_mode import MentionMode

logger = logging.getLogger("flowgate.ai.prompt.mention.service")


def _guides_and_policy(
    *,
    mode: MentionMode,
    continuous: bool,
    prev_doc_id_value: str,
    raw_token: str,
    card_token_rec: Optional[dict],
    group_id: str,
    locale: str,
) -> tuple[str, bool, str, str, str]:
    """Return the scratch body, the continuous flag, the guide header and body, and the policy section."""
    base, is_edit = mode.base, mode.is_edit
    review_continuous, scope_type = mode.review_continuous, mode.scope_type
    # ── Section 6: scratch directory ──────────────────────────────────────────
    # Workers and FlowGate run against the same group-worktree filesystem. Expose
    # the token-owned directory so file submissions satisfy the server boundary.
    s6_body = (
        "Keep every non-source artifact in this token's scratch directory (FLOWGATE_SCRATCH), "
        "never in the source tree, server cwd, or OS temp."
    )
    if not review_continuous:
        s6_body += f" Submission file details: GET {base}/help/items/submit/format"

    # ── Section 7: doc_type guide — REMOVED (set 3, D-0003 "dropped") ──
    # It was already a bare one-line help URL; the always-visible `doc_type` entry of
    # the help index (taught by the central Help block below) absorbs it.

    # ── Clarification guide (embedded query POST + no-choices guard; hoisted to top in assembly) ──
    # Anchor the embedded POST at the document the worker's token is bound to (the
    # inbox/edit spine = prev_doc_id_value); the q route re-aims it to the current
    # work-context document. See _clarification_guide_body.
    #
    # Continuous (unmanned) mode: the Q-registration guard is
    # replaced — not removed — by the delegation/unmanned/no-stop/autonomous block.
    # Edits never run continuously (a rejection rework is a human-gated step), so the
    # branch is guarded by `not is_edit`.
    continuous_mode = continuous and not is_edit
    # Review phase (review_continuous, computed above): the Clarification section becomes the
    # Q-registration guide and the action:new "Artifact registration" section is
    # suppressed below — the worker registers Qs, it does not create the next document.
    if review_continuous:
        s8_header = "Review phase (pre-flight Q registration)"
        s8_body = _continuous_review_guide_body(base, prev_doc_id_value, raw_token, locale)
    elif continuous_mode:
        s8_header = "Continuous work"
        # an unmanned card may still raise a question; it checks the policy and past Q&A first.
        s8_body = (_continuous_guide_body(locale, review_mode=False) + "\n\n"
                   + _question_precheck(base, prev_doc_id_value, locale))
    else:
        s8_header = "Clarification guide"
        s8_body = _clarification_guide_body(base, prev_doc_id_value, raw_token, locale, is_edit=is_edit)

    policy_section, policy_sections = _user_policy(raw_token, card_token_rec, group_id, scope_type, locale)
    # The Q guides point at the inline user question policy only when that block is really in the section; a section that
    # carries only the report or test policy leaves the pointer at the help item (which still has the QA policy).
    if "qa" in policy_sections:
        s8_body = _point_at_inline_policy(s8_body, locale)
    return s6_body, continuous_mode, s8_header, s8_body, policy_section


def _template_and_tools(
    *,
    mode: MentionMode,
    parent_type: str,
    head_type: str,
    project: str,
    raw_token: str,
    action_scope: str,
    self_check_notice: Optional[str],
    locale: str,
) -> tuple[str, str, str]:
    """Return the document template, source tool and Self-check notice sections."""
    base, is_edit = mode.base, mode.is_edit
    review_continuous, scope_type = mode.review_continuous, mode.scope_type
    # ── Document template (set 2): one help pointer, never the body ──
    # The full D/P/L/DB template now lives behind the worker-authenticated help item.
    # New hand-offs point at head_type; edits point at the design document being revised.
    template_section = ""
    tmpl_type = parent_type if is_edit else head_type
    if tmpl_type:
        try:
            if template_provision.has_body_template(tmpl_type):
                template_section = _section(
                    "Document template",
                    template_provision.render_help_pointer(tmpl_type, locale, base),
                )
        except Exception:  # a help pointer must never abort mention generation
            logger.warning(
                "design-template help pointer failed for type=%s",
                tmpl_type, exc_info=True,
            )
            template_section = ""

    source_crud_section = ""
    snapshot_policy_section = ""
    if _include_remote_source_crud(project):
        source_crud_section = _remote_source_crud_section(
            base, raw_token, scope_type,
            action_scope="review" if review_continuous else action_scope, locale=locale
        )
        if not review_continuous and source_crud_section and str(scope_type or "").upper() == "TR":
            from flowgate.delivery.report.self_check import quota as quota
            snapshot_policy_section = self_check_notice or quota.notice(
                {"run_timeout_sec": quota.default_limits().run_timeout_sec}, quota.default_limits().max_runs, locale)
    return template_section, source_crud_section, snapshot_policy_section
