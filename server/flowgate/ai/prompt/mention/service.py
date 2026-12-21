"""Assemble ordered worker prompt sections with token-specific context.

The prompt includes document identity, clarification or continuous-work guidance,
user policy when applicable, the help index, authoring/submission guidance,
reference documents, scratch directory and a final reminder. Questions are
document-bound data registered through POST /q/{doc_id}/questions, not Q documents.
The clarification guide and final reminder discourage offering choices the remote
worker cannot receive answers to.

Shared help items provide detailed authoring, submission and document lookup
formats; inline guidance retains token-specific addresses, credentials and
run-critical requirements. Recent documents are available in the help index,
not rendered directly.

The next document type reflects the workflow head: undecided without a head,
in-progress when the head is running, otherwise the pending head type.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.blocks.compose import compose

import json
import logging
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.core.constants import STEP_NOTE_MAX_CHARS
from flowgate.account.settings.system import source_mode as source_mode_service
from flowgate.delivery.verify.runs import command as test_command_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns.turn import turn_wire
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.workspace.document.core import service as document_service
from flowgate.ai.prompt.blocks.blocks import documents as _documents_block
from flowgate.ai.prompt.blocks.blocks import source_tools as _source_tools_block
# The mention pieces moved to the modules below; every name stays importable from this module.
from flowgate.ai.prompt.mention.section_helpers import (
    BODY_UNREADABLE_ANSWER_REFERENCE, BODY_UNREADABLE_RULES, _DRYRUN_HINT, _HELP_INDEX_HEADER, _HELP_INDEX_TEXT,
    _INVESTIGATION_ONLY_TYPES, _api_base, _document_lookup_lines, _help_index_section, _include_remote_source_crud,
    _remote_source_crud_lines, _remote_source_crud_section, _section,
)
from flowgate.ai.prompt.mention.question_guides import (
    _CLARIFY_TEXT, _CONTINUOUS_REVIEW_REMINDER, _CONTINUOUS_REVIEW_TEXT, _CONTINUOUS_TEXT, _EDIT_TURN_END_TEXT,
    _QUESTION_FORMAT_POINTER, _QUESTION_PRECHECK_BRIEF, _QUESTION_PRECHECK_TEXT, _REMINDER_TEXT,
    _clarification_guide_body, _continuous_guide_body, _continuous_review_guide_body, _continuous_review_reminder,
    _no_choices_reminder, _question_precheck, _question_precheck_brief,
)
from flowgate.ai.prompt.mention.submit_copy import (
    _AUTHORING_GUIDE_POINTER_TEXT, _CHANGED_FILES_REQUIRED_TEXT, _PREDECESSOR_IDENTITY_WARNING_TEXT,
    _REJECTION_RESPONSE_PLACEHOLDER, _REJECTION_RESPONSE_REQUIRED_NOTICE, _REVIEW_FILE_SUBMIT_TEXT,
    _SEQUENCE_EDIT_ITEM_ID_COPY, _SEQUENCE_EDIT_METADATA_COPY, _SUBMIT_BODY_POINTER_TEXT, _SUBMIT_POINTER_TEXT,
    _WORK_INSTRUCTION_LABEL, _authoring_guide_pointer_section,
)
from flowgate.ai.prompt.mention.authoring_guides import (
    _NT_AUTHORING_TEXT, _NT_AUTHORING_TYPES, _TS_AUTHORING_TEXT, _TS_AUTHORING_TYPES, _TS_POSIX_SHELL_GUIDANCE,
    _TS_SPEC_AUTHORING_TEXT, _TS_WINDOWS_SHELL_GUIDANCE, _nt_authoring_section, _ts_authoring_section,
    _ts_host_shell_guidance,
)
from flowgate.ai.prompt.mention.review_rows import (
    _parse_review_findings, identifiable_review_row_id, resolve_current_review_and_row_id,
)
from flowgate.ai.prompt.mention.card_materials import (
    _CARD_MATERIAL_HEADERS, _card_review_materials, _first_card_names, add_card_materials,
)
from flowgate.ai.prompt.mention.workflow_mentions import (
    build_sequence_edit_mention, build_workflow_decision_mention,
)
# AUTO_REPORT_MAP is imported lazily at its use site to avoid a service import cycle.

logger = logging.getLogger(__name__)


# The mention builder and its inputs moved to the modules below; every name stays importable from this module.
from flowgate.ai.prompt.mention.build_context import (  # noqa: E402
    _CH_NO_TURNS_TEXT, _POLICY_POINTER, _card_mention_input, _card_reference_lines, _legacy_card_labels,
    _point_at_inline_policy, _reference_card_labels, _reference_doc_lines, _user_policy, _user_policy_section,
)
from flowgate.ai.prompt.mention.build import build_mention  # noqa: E402


# ``token_mention`` and ``review_mention`` call functions of this module and import it, so importing them here
# would be an import cycle. Their names are exported on first access instead.
def __getattr__(name: str):
    if name == "build_mention_from_token_rec":
        from flowgate.ai.prompt.mention import token_mention
        return token_mention.build_mention_from_token_rec
    if name in ("_scope_context_section", "build_review_mention"):
        from flowgate.ai.prompt.mention import review_mention
        return getattr(review_mention, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ``from flowgate.ai.prompt.mention.service import *`` exports the public names the module had before the split,
# including the two names ``__getattr__`` resolves on first access.
__all__ = [
    "BODY_UNREADABLE_ANSWER_REFERENCE", "BODY_UNREADABLE_RULES", "Optional", "STEP_NOTE_MAX_CHARS",
    "add_card_materials", "annotations", "build_mention", "build_mention_from_token_rec", "build_review_mention",
    "build_sequence_edit_mention", "build_workflow_decision_mention", "compose",
    "conversation_query_service", "document_service", "get_type_name", "identifiable_review_row_id", "json",
    "logger", "logging", "resolve_current_review_and_row_id", "source_mode_service", "template_provision",
    "terminal_prompt", "test_command_service", "tool_registry", "tr_scope_service", "turn_store", "turn_wire",
]
