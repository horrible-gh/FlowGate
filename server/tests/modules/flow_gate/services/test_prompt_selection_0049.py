"""Situation matrix and stage regressions for v02test.0049 the earlier implementation."""
import pytest

from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.ai.prompt import prompt_selection as selection
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.interaction.chat.session import integration

BASE = 'http://h/flowgate/api/v1'


@pytest.fixture
def hooks(monkeypatch):
    saved = dict(chat_run_hooks._handlers)
    chat_run_hooks.clear()
    integration.register()
    yield
    chat_run_hooks.clear()
    for name, handler in saved.items():
        chat_run_hooks.register(name, handler)


@pytest.mark.parametrize('mode', ['read', 'execute', 'edit'])
@pytest.mark.parametrize('unanswered', [False, True, None])
@pytest.mark.parametrize('current_run', [False, True, None])
def test_cli_and_api_situation_matrix(hooks, mode, unanswered, current_run):
    situation = selection.ChatSituation(mode == 'edit', unanswered, current_run)
    raw = integration.provide_chat_tools(None)
    selected = selection.select_chat_guidance(raw, situation)
    visible = [t for t in selected if t['prompt_visible']]
    names = {t['name'] for t in visible}
    text = '\n'.join(chat_run_hooks.chat_mention_sections(BASE, 'test-token', omit=('run_command',), situation=situation))
    assert 'list_card_questions' in names
    assert ('answer_card_question' in names) == (unanswered is not False)
    assert ('BEFORE you submit' in text) == (unanswered is not False)
    assert ('read_flow_recovery_basis' in names) == (current_run is not False)
    assert ('/help/items/conversation/recovery' in text) == (current_run is not False)
    for name in selection._CONTROL_WRITE | selection._DOCUMENT_WRITE:
        assert (name in names) == (mode == 'edit')
    for name in selection._RECOVERY_WRITE:
        assert (name in names) == (mode == 'edit' and current_run is not False)
    assert {'get_ai_options', 'get_card_roles', 'read_card_document', 'read_document_by_id'} <= names
    assert any('attachment' in name for name in names)
    assert '/help/items/documents/access' in text and '/cards/ai_options' in text and '/cards/roles' in text
    assert '{flow_id}' not in text and '{node_key}' not in text
    assert '/help/items/cards/state' in text and '/help/items/attachments/upload_request' in text
    if mode != 'edit':
        descriptions = '\n'.join(t['description'] + t.get('prompt_hint', '') for t in visible)
        for forbidden in ['{flow_id}/cards', '/revisions', 'retry_flow_card', 'restart_flow_run',
                          'revise_document_by_id', 'create_new_document', 'place_flow_cards']:
            assert forbidden not in text
            assert forbidden not in descriptions
        assert '/help/items/cards/place' not in text
        assert '/help/items/documents/edit' not in text
    else:
        assert '/help/items/cards/place' in text
        assert '/help/items/documents/edit' in text
    # Presentation does not mutate the descriptors, handlers, schemas or permission gates.
    for original, result in zip(raw, selected):
        assert 'prompt_visible' not in original
        for key in ['handler', 'schema', 'call_handler', 'own_validation']:
            assert result.get(key) is original.get(key)


@pytest.mark.parametrize('q_value', [[], ['p.m.0001.0002-T'], 'error'])
@pytest.mark.parametrize('run_value', [None, {'run_id': 'graph-run'}, 'error'])
def test_lookup_empty_present_and_failure_are_independent(monkeypatch, q_value, run_value):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.question.repository import questions
    from flowgate.flow.graph.store import run_store
    monkeypatch.setattr(documents, 'get_by_id', lambda doc_id: {'type_code': 'T'})
    seen = []
    def lookup(value, group):
        seen.append(group)
        if value == 'error':
            raise RuntimeError('stored-state read failed')
        return value
    monkeypatch.setattr(questions, 'list_open_doc_ids_by_group', lambda group: lookup(q_value, group))
    monkeypatch.setattr(run_store, 'current_run', lambda group: lookup(run_value, group))
    result = selection.chat_situation('bound-flow', can_write=False)
    assert result.unanswered is (None if q_value == 'error' else bool(q_value))
    assert result.current_run is (None if run_value == 'error' else run_value is not None)
    assert not result.can_write
    assert seen == ['bound-flow', 'bound-flow']


def test_api_hook_uses_admitted_capability_and_stored_state(hooks, monkeypatch):
    monkeypatch.setattr(selection, 'chat_situation', lambda group, can_write: selection.ChatSituation(can_write, False, False))
    for access in [None, 'execute', 'edit']:
        tools = chat_run_hooks.chat_tools({'action_scope': 'chat', 'group_id': 'bound', 'chat_command_access': access})
        visible = {t['name'] for t in tools if t['prompt_visible']}
        assert ('revise_card_document' in visible) == (access == 'edit')
        assert 'answer_card_question' not in visible
        assert 'read_flow_recovery_basis' not in visible


def test_specific_help_survives_api_conversion():
    for path in ['cards/place', 'documents/edit', 'cards/questions', 'conversation/recovery', 'submit/format']:
        item, _, child = path.partition('/')
        prompt = 'Before this action read GET ' + BASE + '/help/items/' + path
        converted = provider_api._api_help_prompt(prompt)
        assert 'read_help with item=' + item + ' and child=' + child in converted
        assert 'GET ' not in converted
    converted = provider_api._api_help_prompt('Keep artifacts in scratch. GET ' + BASE + '/help/items/submit')
    assert 'Keep artifacts in scratch.' in converted


@pytest.fixture
def mention_context(monkeypatch):
    from flowgate.workspace.question import q as q_service
    from flowgate.flow.workflow.pipeline import prompt_copy as prompt_copy_service
    monkeypatch.setattr(mention_service, '_include_remote_source_crud', lambda project: False)
    monkeypatch.setattr(mention_service.template_provision, 'has_body_template', lambda kind: False)
    monkeypatch.setattr(q_service, 'qa_context_doc_ids', lambda doc: [])
    monkeypatch.setattr(prompt_copy_service, '_append_qa_block', lambda *a, **kw: None)
    return dict(project='p', module='m', group='0001', parent_type='D', parent_doc_number='D0002',
                parent_title='Target', parent_doc_id='p.m.0001.0002-D', parent_canonical_doc_id='p.m.0001.0002-D',
                parent_revision_no=3, parent_content_state='readable', head_type='', head_status='',
                scratch_dir='scratch', raw_token='test-token', api_base_url=BASE, action_scope='edit')


def test_first_write_edit_and_rework_keep_only_stage_instructions(mention_context):
    plain = mention_service.build_mention(**mention_context)
    assert 'Read the target document before editing.' in plain
    assert 'review feedback below' not in plain
    assert 'next_type:' not in plain
    assert '"expected_revision": 3' in plain
    assert '/help/items/submit' in plain
    first = mention_service.build_mention(**mention_context, first_write=True)
    assert 'first write, not a revision' in first
    assert '## Revision instructions' not in first
    rework = mention_service.build_mention(**mention_context, edit_reason='rejected',
        current_review={'revision_no': 3, 'verdict': 'issues', 'findings': [{'locus': 'test', 'note': 'fix me'}]},
        rejection_target={'rejection_id': 'r1', 'reason': 'human reason'})
    for expected in ['review feedback below', 'fix me', 'human reason', 'rejection_response', '"rejection_id": "r1"']:
        assert expected in rework
    assert 'next_type:' not in rework
    assert 'body_sha256' not in rework  # detailed format is in submit help


@pytest.mark.parametrize('reason', [None, '', '   ', 123])
def test_rework_without_renderable_reason_does_not_request_feedback(mention_context, reason):
    text = mention_service.build_mention(**mention_context, edit_reason='rejected',
        current_review=None, rejection_target={'rejection_id': 'r1', 'reason': reason})
    assert '## Human rejection (latest)' not in text
    assert 'review feedback below' not in text
    assert 'Read the target document before editing.' in text


def test_preflight_has_q_task_without_artifact_submission(mention_context):
    params = dict(mention_context, action_scope='new', head_type='D', continuous=True, continuous_review_mode=True)
    text = mention_service.build_mention(**params)
    assert 'pre-flight Q registration' in text
    assert '## Artifact registration' not in text
    scratch = text.split('## Scratch directory')[1].split('## Reminder')[0]
    assert 'doc_path' not in scratch and '/help/items/submit' not in scratch
    assert '/q/p.m.0001.0002-D/questions' in text


def test_read_chat_length_before_after(hooks, monkeypatch):
    monkeypatch.setattr(invoke_mention_service.chat_settings_service, 'resolve_chat_settings_safe', lambda user: {})
    monkeypatch.setattr(invoke_mention_service.chat_doc_settings_service, 'context_window',
                        lambda *a, **kw: {'after_seq': 0, 'folded': 0})
    monkeypatch.setattr(mention_service, '_include_remote_source_crud', lambda project: True)
    from flowgate.workspace.question import policy as question_policy
    monkeypatch.setattr(question_policy, 'text', lambda user: '')
    monkeypatch.setattr(selection, 'chat_situation', lambda *a, **kw: selection.ChatSituation(False, False, False))
    params = dict(doc_id='p.m.0001.0003-CH', project='p', module='m', group_name='p.m.0001',
                  raw_token='test-token', token_id='test-id', api_base_url=BASE,
                  source_access='read', command_execution=True)
    after = invoke_mention_service.build_conversation_mention(**params)
    def legacy_sections(base, token, omit=(), **kw):
        return [t['cli_mention'](base, token) for t in integration.provide_chat_tools(None)
                if t['name'] not in omit and callable(t.get('cli_mention'))]
    monkeypatch.setattr(chat_run_hooks, 'chat_mention_sections', legacy_sections)
    before = invoke_mention_service.build_conversation_mention(**params)
    print(f'READ_CHAT_CHARS before={len(before)} after={len(after)}')
    assert len(after) < len(before)
    assert '/help/items/cards/state' in after and '{flow_id}' not in after
    assert after.count('Authorization: Bearer test-token') == 1
    assert 'Bound flow_id: p.m.0001' in after
    assert '/revisions' in before and '/revisions' not in after


def test_conversation_questions_do_not_trigger_card_answer_guidance(monkeypatch):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.question.repository import questions
    from flowgate.flow.graph.store import run_store
    monkeypatch.setattr(questions, 'list_open_doc_ids_by_group', lambda group: ['conversation'])
    monkeypatch.setattr(documents, 'get_by_id', lambda doc: {'type_code': 'CH'})
    monkeypatch.setattr(run_store, 'current_run', lambda group: None)
    assert selection.chat_situation('bound').unanswered is False


def test_review_retains_verdict_without_authoring_instructions(mention_context):
    text = mention_service.build_review_mention(
        token_rec={'project': 'p', 'group_id': 'p.m.0001', 'scratch_dir': 'scratch'},
        target_doc={'doc_id': 'p.m.0001.0002-TR', 'type_code': 'TR', 'seq': 2, 'title': 'Result'},
        api_base_url=BASE, raw_token='test-token')
    assert '## Review instructions' in text and 'verdict values:' in text
    assert '/help/items/submit' in text
    for excluded in ['## Work scope', '## N/T', '## TS', 'next_type:', '## Artifact registration']:
        assert excluded not in text


@pytest.mark.parametrize('head_type', ['TR', 'TS', 'N', 'T', 'D'])
def test_preflight_never_advertises_authoring_or_source_mutation(mention_context, monkeypatch, head_type):
    monkeypatch.setattr(mention_service, '_include_remote_source_crud', lambda project: True)
    params = dict(mention_context, action_scope='new', head_type=head_type, continuous=True, continuous_review_mode=True)
    text = mention_service.build_mention(**params)
    for excluded in ['write, patch', '## Work scope', '## TR test responsibility', '## Artifact registration',
                     '## Document template', '## N/T authoring', '## TS authoring']:
        assert excluded not in text


def test_chat_policy_text_is_in_the_instruction(hooks, monkeypatch):
    # flowgate.v02test.0057 F57-4 (R 3.3, criterion 4): the chat AI receives the chat user's policy itself, not a
    # help link to read before acting (this test pinned the lazy link until then).
    from flowgate.workspace.question import policy as question_policy
    from flowgate.workspace.question.repository import user_policy_sections
    monkeypatch.setattr(invoke_mention_service.chat_settings_service, 'resolve_chat_settings_safe', lambda user: {})
    monkeypatch.setattr(invoke_mention_service.chat_doc_settings_service, 'context_window',
                        lambda *a, **kw: {'after_seq': 0, 'folded': 0})
    monkeypatch.setattr(question_policy, 'text', lambda user, *a, **kw: 'PRIVATE POLICY TEXT')
    monkeypatch.setattr(user_policy_sections, 'get', lambda user, section: {
        'body': {'report': 'REPORT POLICY TEXT', 'test': ''}[section]})
    monkeypatch.setattr(selection, 'chat_situation', lambda *a, **kw: selection.ChatSituation())
    text = invoke_mention_service.build_conversation_mention(
        doc_id='p.m.0001.0003-CH', project='p', module='m', group_name='p.m.0001',
        raw_token='test-token', token_id='test-id', api_base_url=BASE, command_execution=True)
    assert text.count('PRIVATE POLICY TEXT') == 1 and text.count('REPORT POLICY TEXT') == 1
    assert '[사용자 질의 방침]' in text and '[사용자 레포트 방침]' in text and '[사용자 테스트 방침]' not in text
    assert '명시적으로 지시한 것이 이 방침과 부딪히면 지시를 따르십시오' in text
    assert 'Before taking action or asking the user' not in text
    assert text.count('Authorization: Bearer test-token') == 1
