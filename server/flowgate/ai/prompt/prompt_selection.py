"""Select prompt guidance from facts; this module never grants tool permissions."""
from __future__ import annotations

import logging
from dataclasses import dataclass


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChatSituation:
    can_write: bool = False
    unanswered: bool | None = None
    current_run: bool | None = None


def chat_situation(group_id, *, can_write=False):
    """Read stored state of the bound Flow only. Failed reads are not empty results."""
    unanswered = current_run = None
    if group_id:
        try:
            from flowgate.workspace.document.repository import documents
            from flowgate.workspace.question.repository import questions
            rows = questions.list_open_doc_ids_by_group(group_id)
            if rows is not None:
                # Match the card-Q list: conversation questions are not card questions.
                docs = (documents.get_by_id(doc_id) for doc_id in rows)
                unanswered = any(doc and doc.get("type_code") != "CH" for doc in docs)
        except Exception:
            logger.warning("chat unanswered-Q guidance lookup failed", exc_info=True)
        try:
            from flowgate.flow.graph.store import run_store
            current_run = run_store.current_run(group_id) is not None
        except Exception:
            logger.warning("chat current-run guidance lookup failed", exc_info=True)
    return ChatSituation(can_write=can_write is True, unanswered=unanswered, current_run=current_run)


_CONTROL_WRITE = {'place_flow_cards', 'move_flow_cards', 'start_flow_run', 'set_card_roles'}
_DOCUMENT_WRITE = {'revise_card_document', 'revise_document_by_id', 'create_new_document'}
_RECOVERY_WRITE = {'retry_flow_card', 'restart_flow_run'}
_RECOVERY = _RECOVERY_WRITE | {'read_flow_recovery_basis'}
_READ_DESCRIPTIONS = {
    'get_ai_options': 'Read available AI options and role groups for this Flow.',
    'get_card_roles': 'Read the AI roles and settings of a card owned by this chat.',
    'read_card_document': 'Read the full body, doc_id and revision_no of one card document. Report read errors honestly.',
    'read_document_by_id': 'Read an existing project document by doc_id, including content and revision_no. Never ask for card coordinates. Report read errors honestly.',
    'read_flow_recovery_basis': 'Read the Flow or card input basis. Unknown is not main/latest; only actual_basis is materialized.',
}


# The help leaf a write tool's contract lives in (0061 card 6: leaf addresses only).
_TOOL_LEAF = {
    'place_flow_cards': 'cards/place', 'start_flow_run': 'cards/run', 'set_card_roles': 'cards/roles',
    'move_flow_cards': 'cards/subflow',
    'revise_card_document': 'documents/edit', 'revise_document_by_id': 'documents/edit_by_id',
    'create_new_document': 'documents/edit_by_id',
    'retry_flow_card': 'conversation/recovery', 'restart_flow_run': 'conversation/recovery',
}


def _pointer(topic, base):
    leaves = {
        'control': ('cards/place', 'cards/run', 'cards/roles'),
        'documents': ('documents/edit', 'documents/edit_by_id'),
        'recovery': ('conversation/recovery',),
        'questions': ('cards/questions',),
    }[topic]
    return "\n".join(f"GET {base.rstrip('/')}/help/items/{leaf}" for leaf in leaves)

def _section(name, situation, base, token):
    base = base.rstrip('/')
    if name == 'discard_flow_card':
        # The discard addresses live in cards/state help (filled with this Flow), like the other contracts.
        return (f'Card discard or its cancel (execute, edit and edit-once chats; never reading mode): '
                f'GET {base}/help/items/cards/state')
    if name == 'convert_flow_root_kind':
        # The bug/requirement judgement, its marker and the R<->B conversion address live in cards/state too.
        return f'Requirement/bug kind: judgement, marker, R<->B (never reading mode): GET {base}/help/items/cards/state'
    # CLI discovery is lazy; detailed contracts remain available through help.
    leaves = {
        'get_ai_options': ['cards/ai_options', 'cards/roles'],
        'read_card_document': ['documents/access'],
        'read_flow_recovery_basis': ['conversation/recovery'],
        'list_card_questions': ['cards/questions'],
        'read_flow_canvas': ['cards/state'],
        'request_attachment_upload': ['attachments/upload_request'],
    }.get(name, [])
    if situation.can_write:
        if name == 'get_ai_options':
            leaves += ['cards/place', 'cards/run']
        elif name == 'read_card_document':
            leaves += ['documents/edit', 'documents/edit_by_id']
    lines = [f'GET {base}/help/items/{leaf}' for leaf in leaves]
    if name == 'list_card_questions' and situation.unanswered is not False:
        lines.append('Read card-question help and answer pending Q BEFORE you submit your turn.')
    return '\n'.join(lines)



def select_chat_guidance(tools, situation):
    """Copy descriptors, retaining handlers/schemas even when not advertised to the model."""
    from flowgate.ai.prompt.blocks.matrix import Facts, select
    leaves = select(Facts("chat", situation.can_write, situation.unanswered, situation.current_run))
    selected = []
    for original in tools:
        tool = dict(original)
        name = tool['name']
        hidden = (not situation.can_write and name in (_CONTROL_WRITE | _DOCUMENT_WRITE | _RECOVERY_WRITE))
        hidden |= "conversation/recovery" not in leaves and name in _RECOVERY
        hidden |= 'cards/questions' not in leaves and name == 'answer_card_question'
        tool['prompt_visible'] = not hidden
        if name in _READ_DESCRIPTIONS:
            tool['description'] = _READ_DESCRIPTIONS[name]
            tool.pop('prompt_hint', None)
        item = _TOOL_LEAF.get(name)
        if item:
            tool['description'] = f"{name}: before use, call read_help with item={item}. Report errors honestly."
            tool.pop('prompt_hint', None)
        # The old combined CLI sections live unchanged in detailed help.
        if name in (_CONTROL_WRITE | _DOCUMENT_WRITE | _RECOVERY | {'list_card_questions'}):
            tool.pop('cli_mention', None)
        if name in {'get_ai_options', 'read_card_document', 'read_flow_recovery_basis', 'list_card_questions',
                    'read_flow_canvas', 'request_attachment_upload', 'discard_flow_card',
                    'convert_flow_root_kind'}:
            tool['cli_mention'] = lambda base, token, name=name: _section(name, situation, base, token)
        if name == 'list_card_questions':
            tool['description'] = 'List questions on this Flow; doc_id and include_answered can select historical questions.'
            if situation.unanswered is False:
                tool.pop('prompt_hint', None)
            else:
                tool['prompt_hint'] = ('Before answering card questions, call read_help with item=cards/questions. '
                                       'Answer before submitting the turn.')
        elif name == 'answer_card_question':
            tool['description'] = ('Answer a card question before submitting the turn. Reading mode may answer. '
                                   'Before use, call read_help with item=cards/questions; report refusals honestly.')
        selected.append(tool)
    return selected
