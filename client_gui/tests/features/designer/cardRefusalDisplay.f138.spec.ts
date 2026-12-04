/**
 * flowgate.v02test.F138 TC4 / TC7 (시안 qek7riij v2).
 *
 * TC4 — a card whose AI was refused at its start tells the real reason: the AI 사용 불가 badge's hover (the Canvas card
 * head icon, and the Inspector state pill) words `dispatch.start_failure.reason` as one line, and the run result window
 * shows a cause box under its failure line (what was blocked, which AI and whose, what to do, the reason code).
 * TC7 — another user's personal AI on a card is shown with an owner badge (its hover: where it runs, who may set it
 * back) instead of "(없는 AI)"; a really missing AI keeps "(없는 AI)"; the options list never gains that AI.
 */
import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import type { FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import { CARD_REFUSAL_REASONS, cardStateReasonText, cardStateView, type CardRunFacts } from '@/features/designer/center/graph/cardStateView'
import RunResultWindow from '@/features/ai/runResult/RunResultWindow.vue'
import runResultMessages from '@/features/ai/runResult/messages'
import { REFUSAL_REASONS, copyText, eventLine, failureLine, messageErrorText, nodeLine, refusalCause } from '@/features/ai/runResult/runResultView'
import AiRoleSelect from '@/features/ai/roles/AiRoleSelect.vue'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import { toCardAiRoles } from '@/features/document/api/settingsRoleValues'
import { cardRoleRows } from '@/features/designer/inspector/features/settings/cardRolesModel'
import { prepareInspectorI18n } from './inspector/support/inspectorSupport'

const i18n = prepareInspectorI18n()
i18n.global.mergeLocaleMessage('ko', { gui: { runResult: runResultMessages.ko } })
const tr = (key: string, values?: Record<string, unknown>) => (values ? i18n.global.t(key, values) : i18n.global.t(key))
const te = (key: string) => i18n.global.te(key, 'ko')
type Locale = 'ko' | 'en' | 'ja'
const LOCALES: readonly Locale[] = ['ko', 'en', 'ja']
const DESIGNER = { ko, en, ja } as const

let wrapper: VueWrapper<any> | null = null
afterEach(() => { wrapper?.unmount(); wrapper = null; i18n.global.locale.value = 'ko'; document.body.innerHTML = '' })

const refused = (fields: Partial<CardRunFacts> = {}): CardRunFacts => ({
  status: 'open', stage: 'result', dispatchErrorCode: 'ai_unavailable:start_refused:provider_unavailable', nodeRunning: false,
  waitReason: { code: 'ai_unavailable', role: 'execution', detail: 'start_refused:provider_unavailable' }, ...fields,
})

describe('TC4 — the AI 사용 불가 badge words the refused card AI reason', () => {
  it('the card state keeps AI 사용 불가 and takes the refusal reason', () => {
    expect(cardStateView(refused({ startRefusalReason: 'owner_no_project_access' })))
      .toMatchObject({ key: 'ai_unavailable', tone: 'danger', reason: 'start_refusal:owner_no_project_access' })
    // no reason told (an older server, another failure): the wait's own detail as before
    expect(cardStateView(refused())?.reason).toBe('start_refused:provider_unavailable')
  })

  it('every known reason has its one line in ko / en / ja; an unknown one is shown as its code', () => {
    const t = (key: string) => `<${key}>`
    for (const reason of CARD_REFUSAL_REASONS) {
      expect(cardStateReasonText(cardStateView(refused({ startRefusalReason: reason })), t)).toBe(`<gui.designer.center.card_refusal_reasons.${reason}>`)
      for (const locale of LOCALES) expect(typeof (DESIGNER[locale].designer.center.card_refusal_reasons as Record<string, string>)[reason]).toBe('string')
    }
    expect(cardStateReasonText(cardStateView(refused({ startRefusalReason: 'something_new' })), t)).toBe('something_new')
  })

  it('v3 C4: the card head badge shows a 2-line bubble on hover and on keyboard focus, never a title tooltip', async () => {
    const data: FlowGateNodeData = { kind: 'task', title: '카드', state: 'in_progress', selected: false,
      cardState: cardStateView(refused({ startRefusalReason: 'owner_no_project_access' }))! }
    wrapper = mount(FlowNodeCard, { props: { id: 'gn_refused', data }, global: { plugins: [i18n], stubs: { Handle: true } }, attachTo: document.body })
    const badge = wrapper.get('[data-test="designer-canvas-node-card-state"]')
    expect(badge.attributes('data-state')).toBe('ai_unavailable')
    expect(badge.attributes('title')).toBeUndefined()
    expect(badge.attributes('aria-label')).toBe('AI 사용 불가 · 카드 AI 소유자에게 프로젝트 권한 없음')
    expect(badge.attributes('tabindex')).toBe('0')
    expect(document.body.querySelector('[data-test="ai-unavailable-tip"]')).toBeNull()
    await badge.trigger('mouseenter')
    const tip = document.body.querySelector('[data-test="ai-unavailable-tip"]')!
    expect(tip.getAttribute('role')).toBe('tooltip')
    expect(tip.querySelector('[data-test="ai-unavailable-tip-cause"]')!.textContent).toBe('AI 사용 불가 · 카드 AI 소유자에게 프로젝트 권한 없음')
    expect(tip.querySelector('[data-test="ai-unavailable-tip-more"]')!.textContent).toBe('실행 결과 [상세]에서 원인을 볼 수 있습니다')
    expect(badge.attributes('aria-describedby')).toBe(tip.id)
    await badge.trigger('mouseleave')
    expect(document.body.querySelector('[data-test="ai-unavailable-tip"]')).toBeNull()
    await badge.trigger('focus')
    expect(document.body.querySelector('[data-test="ai-unavailable-tip"]')).not.toBeNull()
  })

  it('v3 C4: a card whose cause is not told (an older record) shows "AI 사용 불가" alone', async () => {
    const data: FlowGateNodeData = { kind: 'task', title: '카드', state: 'in_progress', selected: false, cardState: cardStateView(refused())! }
    wrapper = mount(FlowNodeCard, { props: { id: 'gn_old', data }, global: { plugins: [i18n], stubs: { Handle: true } }, attachTo: document.body })
    await wrapper.get('[data-test="designer-canvas-node-card-state"]').trigger('mouseenter')
    expect(document.body.querySelector('[data-test="ai-unavailable-tip-cause"]')!.textContent).toBe('AI 사용 불가')
    expect(document.body.querySelector('[data-test="ai-unavailable-tip-more"]')).toBeNull()
  })

  it('v3 C9: the role assignment stage\'s cause (the wait\'s detail) is worded, never the bare code', () => {
    const off = (detail: string) => refused({ dispatchErrorCode: `ai_unavailable:${detail}`, waitReason: { code: 'ai_unavailable', role: 'execution', detail } })
    const t = (key: string) => (ko.designer.center.card_refusal_reasons as Record<string, string>)[key.split('.').pop()!] ?? key
    expect(cardStateReasonText(cardStateView(off('ai_disabled')), t)).toBe('소유자가 카드 AI를 꺼 둠')
    expect(cardStateReasonText(cardStateView(off('system_ai_disabled')), t)).toBe('관리자가 카드 AI를 꺼 둠')
    expect(cardStateReasonText(cardStateView(off('ai_deleted')), t)).toBe('카드 AI가 삭제됨')
    expect(cardStateReasonText(cardStateView(off('ai_not_allowed')), t)).toBe('프로젝트에서 허용되지 않은 AI')
    expect(cardStateReasonText(cardStateView(off('ai_check_unreadable')), t)).toBe('AI 정보 확인 실패')
  })
})

function failedResult(cause: Record<string, unknown> | null, role = 'execution') {
  return toFlowCommandResult({
    run_id: 'run_1', flow_id: 'f116-lines-qa.lines.0014', command_seq: 5, latest: true, scope: 'step',
    started_at: '2026-12-03T00:00:00.000+00:00', ended_at: '2026-12-03T00:00:01.000+00:00', ended: true, state: 'failed',
    idle_reason: 'error', next_state: 'error', counts: { done: 0, failed: 1, waiting: 0 },
    nodes: [{ node_key: 'gn_2', title: 'F138 소유자 AI 작업', doc_type: 'T', status: 'open', outcome: 'failed', stage: 'result',
      reason: 'stage_failed', detail: 'start_refused:provider_unavailable: owner_no_project_access' }],
    failure: { node_key: 'gn_2', title: 'F138 소유자 AI 작업', code: 'stage_failed', role,
      detail: 'start_refused:provider_unavailable: owner_no_project_access', at: null, ...(cause ? { cause } : {}) },
    failures: [], roles: { instruction: [], execution: [], review: [] }, message_count: 0, messages: [],
  })
}

describe('TC4 — the run result window shows the real cause', () => {
  const OWNER = { reason: 'owner_no_project_access', provider_id: 'aip_f138own', provider_name: 'F138 Owner Claude (AG)', owner_name: 'f138_owner' }

  it('reads failure.cause', () => {
    expect(failedResult(OWNER).failure?.cause).toEqual({ reason: 'owner_no_project_access', providerId: 'aip_f138own',
      providerName: 'F138 Owner Claude (AG)', ownerName: 'f138_owner' })
    expect(failedResult(null).failure?.cause).toBeUndefined()
  })

  it('ko: what was blocked, which AI and whose, what to do, the code', () => {
    wrapper = mount(RunResultWindow, { props: { result: failedResult(OWNER), open: true }, global: { plugins: [i18n] }, attachTo: document.body })
    const box = document.body.querySelector('[data-test="run-result-cause"]')!
    expect(box).not.toBeNull()
    expect(box.querySelector('[data-test="run-result-cause-title"]')!.textContent).toBe('카드 AI의 소유자가 이 프로젝트에서 작업할 수 없습니다')
    expect(box.querySelector('[data-test="run-result-cause-ai"]')!.textContent).toBe('실행 AI F138 Owner Claude (AG) · 소유자 f138_owner')
    expect(box.querySelector('[data-test="run-result-cause-action"]')!.textContent).toBe('소유자에게 이 프로젝트 권한을 주거나, 카드 AI를 다른 AI로 바꾸세요.')
    expect(box.querySelector('[data-test="run-result-cause-code"]')!.textContent).toBe('owner_no_project_access')
  })

  it('a system AI has no owner; an unknown reason keeps its code; no cause shows no box', () => {
    wrapper = mount(RunResultWindow, { props: { result: failedResult({ reason: 'something_new', provider_id: 'aip_sys', provider_name: 'Claude Opus 5.5', owner_name: null }, 'review'), open: true }, global: { plugins: [i18n] }, attachTo: document.body })
    expect(document.body.querySelector('[data-test="run-result-cause-title"]')!.textContent).toBe('카드 AI를 시작할 수 없습니다')
    expect(document.body.querySelector('[data-test="run-result-cause-ai"]')!.textContent).toBe('검수 AI Claude Opus 5.5')
    expect(document.body.querySelector('[data-test="run-result-cause-action"]')).toBeNull()
    expect(document.body.querySelector('[data-test="run-result-cause-code"]')!.textContent).toBe('something_new')
    wrapper.unmount(); document.body.innerHTML = ''
    wrapper = mount(RunResultWindow, { props: { result: failedResult(null), open: true }, global: { plugins: [i18n] }, attachTo: document.body })
    expect(document.body.querySelector('[data-test="run-result-failure"]')).not.toBeNull()
    expect(document.body.querySelector('[data-test="run-result-cause"]')).toBeNull()
  })

  it('v3 C1/C2: the failure line and the steps line say "AI를 시작하지 못했습니다" with no code', () => {
    wrapper = mount(RunResultWindow, { props: { result: failedResult(OWNER), open: true }, global: { plugins: [i18n] }, attachTo: document.body })
    const line = document.body.querySelector('[data-test="run-result-failure"]')!.textContent!
    expect(line).toContain('F138 소유자 AI 작업: AI를 시작하지 못했습니다')
    expect(line).not.toContain('(')
    expect(line).not.toContain('start_refused')
    expect(nodeLine(tr, te, failedResult(OWNER).nodes[0])).toBe('F138 소유자 AI 작업 · 실패 (AI를 시작하지 못했습니다)')
    // another stage failure keeps its own words
    const other = { ...failedResult(OWNER).nodes[0], detail: 'review_not_started: document_not_submitted' }
    expect(nodeLine(tr, te, other)).toBe('F138 소유자 AI 작업 · 실패 (단계를 진행하지 못했습니다)')
  })

  it('v3 C10: an unusable card AI (role assignment stage) says "AI를 사용할 수 없습니다" with no code, and shows the ai_disabled cause box', () => {
    const off = toFlowCommandResult({
      run_id: 'run_6', flow_id: 'f', command_seq: 1, latest: true, scope: 'full', ended: true, state: 'failed', idle_reason: 'error',
      next_state: 'error', counts: { done: 0, failed: 1, waiting: 0 },
      nodes: [{ node_key: 'gn_2', title: 'F138 소유자 AI 작업', status: 'open', outcome: 'failed', reason: 'ai_unavailable', detail: 'ai_disabled' }],
      failure: { node_key: 'gn_2', title: 'F138 소유자 AI 작업', code: 'ai_unavailable', role: 'execution', detail: 'ai_disabled', at: null,
        cause: { reason: 'ai_disabled', provider_id: 'aip_f138own', provider_name: 'F138 Owner Claude (AG)', owner_name: 'f138_owner' } },
      failures: [], roles: { instruction: [], execution: [], review: [] }, message_count: 0, messages: [],
    })
    expect(failureLine(tr, te, off)).toBe('F138 소유자 AI 작업: AI를 사용할 수 없습니다')
    expect(refusalCause(tr, te, off)).toEqual({ title: '카드 AI가 꺼져 있습니다(소유자의 AI 설정)', ai: '실행 AI F138 Owner Claude (AG) · 소유자 f138_owner',
      action: '소유자가 AI 설정에서 켜거나, 카드 AI를 다른 AI로 바꾸세요.', code: 'ai_disabled' })
  })

  it('v3 C6/C7: [상세] — the 실행 record\'s full error gains the cause\'s sentence; the 오류 line keeps its code', () => {
    const detail = toFlowCommandResult({
      run_id: 'run_1', flow_id: 'f', command_seq: 1, latest: true, scope: 'full', ended: true, state: 'failed', idle_reason: 'error',
      next_state: 'error', counts: { done: 0, failed: 1, waiting: 0 }, nodes: [], failure: null, failures: [],
      roles: { instruction: [], execution: [], review: [] }, message_count: 2,
      messages: [
        { kind: 'invocation', inv_id: 'refused#1', role: 'execution', node_key: 'gn_2', title: 'F138 소유자 AI 작업', result: 'admission_refused',
          error_text: 'result: admission_refused (provider_unavailable)\nreason: owner_no_project_access', error: true, body: '', body_source: 'none', cause: OWNER },
        { kind: 'event', event: 'failure', code: 'stage_failed', detail: 'start_refused:provider_unavailable: owner_no_project_access', node_key: 'gn_2', error: true },
      ],
    })
    expect(messageErrorText(tr, te, detail.messages[0])).toBe('result: admission_refused (provider_unavailable)\nreason: owner_no_project_access\n'
      + 'detail: 카드 AI의 소유자가 이 프로젝트에서 작업할 수 없습니다 (실행 AI F138 Owner Claude (AG) · 소유자 f138_owner)')
    expect(eventLine(tr, te, detail.messages[1])).toBe('AI를 시작하지 못했습니다 (start_refused:provider_unavailable: owner_no_project_access)')
    expect(copyText(tr, te, detail, 'ko')).toContain('detail: 카드 AI의 소유자가 이 프로젝트에서 작업할 수 없습니다')
  })

  it('every known reason has its title and action in ko / en / ja', () => {
    for (const locale of LOCALES) {
      const refusal = runResultMessages[locale].refusal as { title: Record<string, string>; action: Record<string, string> }
      for (const reason of REFUSAL_REASONS) {
        expect(typeof refusal.title[reason]).toBe('string')
        expect(typeof refusal.action[reason]).toBe('string')
      }
    }
  })
})

describe('TC7 — another user\'s personal AI is shown with its owner badge', () => {
  const props = (extra: Record<string, unknown> = {}) => ({ modelValue: { kind: 'assigned', providerId: 'aip_f138own' }, providers: [{ id: 'aip_sys', name: 'Claude Opus 5.5' }],
    label: '실행 AI', displayName: 'F138 Owner Claude (AG)', state: 'assigned_ok', plain: true, ...extra })

  it('the name without "(없는 AI)" and an owner badge whose hover tells where it runs', async () => {
    wrapper = mount(AiRoleSelect, { props: props({ ownerName: 'f138_owner' }), global: { plugins: [i18n] }, attachTo: document.body })
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('assigned:aip_f138own')
    expect(wrapper.get('option[value="assigned:aip_f138own"]').text()).toBe('F138 Owner Claude (AG)')
    const badge = wrapper.get('[data-test="ai-role-owner"]')
    expect(badge.text()).toContain('f138_owner의 개인 AI')
    // v3 C11: the chip is inside the select box, right after the AI name (not a sibling of the select)
    const field = wrapper.get('.ai-role-field')
    expect(field.find('select').exists()).toBe(true)
    expect(field.find('[data-test="ai-role-value"]').text()).toContain('F138 Owner Claude (AG)')
    expect(field.find('[data-test="ai-role-owner"]').exists()).toBe(true)
    // v3 C12: a bubble, never a title tooltip — 🔒, the owner in bold, where it runs; then who may change it
    expect(badge.attributes('title')).toBeUndefined()
    expect(badge.attributes('aria-label')).toContain('소유자의 Agent에서, 소유자의 프로젝트 권한으로 실행됩니다')
    await badge.trigger('mouseenter')
    const tip = document.body.querySelector('[data-test="ai-role-owner-tip"]')!
    expect(tip.getAttribute('role')).toBe('tooltip')
    expect(tip.querySelector('strong')!.textContent).toBe('f138_owner')
    expect(tip.textContent).toContain('🔒 f138_owner의 개인 AI입니다. 이 카드는 소유자의 Agent에서, 소유자의 프로젝트 권한으로 실행됩니다.')
    expect(tip.textContent).toContain('다른 AI(시스템 AI·내 AI)로 바꿀 수 있습니다. 이 AI로 되돌리는 것은 소유자만 할 수 있습니다.')
    await badge.trigger('mouseleave')
    expect(document.body.querySelector('[data-test="ai-role-owner-tip"]')).toBeNull()
    // the options list never gains another user's AI beyond the stored value itself
    expect(wrapper.findAll('option').map(o => o.attributes('value'))).toEqual(['', 'not_used', 'assigned:aip_sys', 'assigned:aip_f138own'])
  })

  it('a really missing AI keeps "(없는 AI)" and no badge; not plain it keeps its ⚠', () => {
    wrapper = mount(AiRoleSelect, { props: props({ plain: false }), global: { plugins: [i18n] } })
    expect(wrapper.get('option[value="assigned:aip_f138own"]').text()).toBe('F138 Owner Claude (AG) (없는 AI)')
    expect(wrapper.find('[data-test="ai-role-owner"]').exists()).toBe(false)
    expect(wrapper.find('[role="img"]').exists()).toBe(true)
    wrapper.unmount()
    wrapper = mount(AiRoleSelect, { props: props({ plain: false, ownerName: 'f138_owner' }), global: { plugins: [i18n] } })
    expect(wrapper.find('[role="img"]').exists()).toBe(false)                    // a foreign AI is no missing AI
  })

  it('ai_roles reads owner_display_name; the row keeps it only while its AI is the one the server read', () => {
    const roles = toCardAiRoles({ card_init_state: 'initialized', roles: {
      execution: { state: 'assigned_ok', outcome: 'ai', source: 'card_explicit', provider_id: 'aip_f138own', display_name: 'F138 Owner Claude (AG)',
        cause: null, selected: { kind: 'assigned', provider_id: 'aip_f138own' }, owner_display_name: 'f138_owner' },
      review: { state: 'not_used', outcome: 'no_review', source: 'card_explicit', provider_id: null, display_name: null, cause: null, selected: { kind: 'not_used' } },
    }, options_state: 'ok', options: [] })
    expect(roles.roles.execution?.ownerName).toBe('f138_owner')
    expect(roles.roles.review && 'ownerName' in roles.roles.review).toBe(false)
    expect(cardRoleRows(roles, 'use').find(r => r.role === 'execution')?.ownerName).toBe('f138_owner')
    const picked = cardRoleRows(roles, 'use', { execution_role: { kind: 'assigned', providerId: 'aip_sys' } })
    expect(picked.find(r => r.role === 'execution')?.ownerName).toBeNull()
  })
})
