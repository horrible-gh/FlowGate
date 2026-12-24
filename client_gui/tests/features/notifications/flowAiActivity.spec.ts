// The bell: a progress mark while an AI works in a Flow of the project (open or not), and the run tab's rows of the
// Q-answer AIs as "<card name> · Answer Q". A Flow nobody opened still turns the mark on and lists its rows.
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import DesignerHeader from '@/features/designer/top/DesignerHeader.vue'
import NotificationRunsTab from '@/features/notifications/NotificationRunsTab.vue'
import { flowAiActivity, mergeFlowAiActivity, NO_FLOW_AI_ACTIVITY, runHasWorkingAi } from '@/features/notifications/flowAiActivity'
import { normalizeFlowActivity } from '@/features/notifications/notificationApi'
import type { FlowQaResponder } from '@/features/project/types'

const responder = (over: Partial<FlowQaResponder> = {}): FlowQaResponder => ({
  label: '작업 A · Q 답변', nodeKey: 'gn_a', cardName: '작업 A', itemId: 11, seq: 1, docId: 'p.m.0001.0002-T',
  responderRunId: 'air_r1', providerId: 'aip_b', state: 'answering', ...over,
})

describe('the run tab and the bell follow the Q-answer AIs', () => {
  it('flowAiActivity: an AI working in any open Flow (executions or a held question); rows per question with their Flow', () => {
    expect(flowAiActivity([])).toBe(NO_FLOW_AI_ACTIVITY)
    expect(flowAiActivity([{ flowId: 'f1', flowName: 'F1', run: { status: 'idle', runningExecutionCount: 0, qaResponding: false } }]).active).toBe(false)
    expect(runHasWorkingAi({ status: 'running', runningExecutionCount: 1 })).toBe(true)
    expect(runHasWorkingAi({ status: 'idle', qaResponding: true })).toBe(true)        // waiting for a responder to start
    expect(runHasWorkingAi(null)).toBe(false)
    const activity = flowAiActivity([
      { flowId: 'f1', flowName: 'F1', run: { status: 'running', runningExecutionCount: 0, qaResponding: true, qaResponders: [responder(), responder()] } },
      { flowId: 'f2', flowName: 'F2', run: { status: 'running', runningExecutionCount: 2 } },
      { flowId: 'f3', flowName: 'F3', run: null },
    ])
    expect(activity.active).toBe(true)
    expect(activity.qaResponders.map((r) => [r.key, r.flowName, r.label])).toEqual([['f1:11', 'F1', '작업 A · Q 답변']])
  })

  it('the run tab lists each Q-answer AI as "<card name> · Answer Q" with its Flow and state, for anyone who reads the run', async () => {
    const qaRows = [
      { ...responder(), key: 'f1:11', flowId: 'f1', flowName: 'Flow 1' },
      { ...responder({ itemId: 12, seq: 2, state: 'retry_wait', responderRunId: null, docId: null }), key: 'f1:12', flowId: 'f1', flowName: 'Flow 1' },
    ]
    const { wrapper } = await mountApp(NotificationRunsTab, { props: { rows: [], projectName: 'Alpha', busy: [], qaRows } })
    const items = wrapper.findAll('[data-test="notification-qa-responder"]')
    expect(items.map((item) => item.get('[data-test="notification-qa-responder-label"]').text())).toEqual(['작업 A · Q 답변', '작업 A · Q 답변'])
    expect(items.map((item) => item.get('[data-test="notification-qa-responder-state"]').text())).toEqual(['답변 중', '다시 시도 대기'])
    expect(items[0].text()).toContain('Flow 1')
    expect(wrapper.text()).not.toContain(i18n.global.t('gui.designer.top.notifications.empty_runs'))
    await items[0].get('[data-test="notification-qa-responder-open"]').trigger('click')
    expect(wrapper.emitted('open-document')).toEqual([['p.m.0001.0002-T']])
    expect(items[1].get('[data-test="notification-qa-responder-open"]').attributes('disabled')).toBeDefined()
  })

  it('the project-wide read: Flows with a live AI and the live responders with their card ("<card name> · Answer Q")', () => {
    const read = normalizeFlowActivity({ ok: true, flows: [{ group_id: 'f2', ai_runs: 2 }, { group_id: 'f9', ai_runs: 0 }, { ai_runs: 1 }],
      runs: [{ run_id: 'air_x', group_id: 'f2', doc_ref: 'p.m.0002.0003-T', kind: 'qa_answer', node_key: 'gn_b', card_name: '작업 B', item_seq: 3 },
        { run_id: 'air_y', group_id: 'f2', doc_ref: 'p.m.0002.0004-T', kind: 'qa_answer', node_key: null, card_name: null, item_seq: 1 },
        { group_id: 'f2', kind: 'qa_answer' }] })
    expect(read.flows).toEqual([{ flowId: 'f2', aiRuns: 2, projectId: null, projectName: null, flowTitle: null }])
    expect(read.responders.map((r) => [r.flowId, r.label, r.seq, r.docId, r.responderRunId, r.state])).toEqual([
      ['f2', '작업 B · Q 답변', 3, 'p.m.0002.0003-T', 'air_x', 'answering'],
      ['f2', 'p.m.0002.0004-T · Q 답변', 1, 'p.m.0002.0004-T', 'air_y', 'answering'],   // no card found: by its document
    ])
    expect(normalizeFlowActivity(null)).toEqual({ flows: [], responders: [] })
  })

  it('mergeFlowAiActivity: a Flow nobody opened still turns the mark on and lists its rows; an open Flow\'s row is listed once', () => {
    const names = new Map([['f1', 'Flow 1'], ['f2', 'Flow 2']])
    const open = flowAiActivity([{ flowId: 'f1', flowName: 'Flow 1', run: { status: 'running', qaResponding: true, qaResponders: [responder()] } }])
    const project = normalizeFlowActivity({ flows: [{ group_id: 'f1', ai_runs: 1 }, { group_id: 'f2', ai_runs: 1 }],
      runs: [{ run_id: 'air_r1', group_id: 'f1', kind: 'qa_answer', node_key: 'gn_a', card_name: '작업 A', item_seq: 1 },
        { run_id: 'air_x', group_id: 'f2', doc_ref: 'd2', kind: 'qa_answer', node_key: 'gn_b', card_name: '작업 B', item_seq: 3 },
        { run_id: 'air_z', group_id: 'other.flow', kind: 'qa_answer', node_key: 'gn_c', card_name: '남의 카드', item_seq: 1 }] })
    const merged = mergeFlowAiActivity(open, project, names)
    expect(merged.active).toBe(true)
    expect(merged.qaResponders.map((r) => [r.flowName, r.label, r.responderRunId])).toEqual([
      ['Flow 1', '작업 A · Q 답변', 'air_r1'],                                    // the open Flow's run read, once
      ['Flow 2', '작업 B · Q 답변', 'air_x'],                                     // not open here: from the project read
    ])
    // nothing open: a live AI of a project Flow alone turns the mark on
    const quiet = mergeFlowAiActivity(NO_FLOW_AI_ACTIVITY, normalizeFlowActivity({ flows: [{ group_id: 'f2', ai_runs: 1 }], runs: [] }), names)
    expect(quiet).toEqual({ active: true, qaResponders: [] })
    expect(mergeFlowAiActivity(NO_FLOW_AI_ACTIVITY, normalizeFlowActivity({ flows: [{ group_id: 'other.flow', ai_runs: 1 }] }), names)).toBe(NO_FLOW_AI_ACTIVITY)
    expect(mergeFlowAiActivity(open, null, names)).toBe(open)                   // not read yet / unreadable: the open tabs alone
  })

  it('the bell reads the project-wide activity itself: a Flow not open in this Designer shows the mark and its row', async () => {
    signedIn()
    apiFake.on('GET /api/v1/*', apiFake.ok({}))                                   // the header's other reads answer empty
    apiFake.on('GET /api/v1/ai-invoke/flow-activity', apiFake.ok({ ok: true, flows: [{ group_id: 'p.m.0002', ai_runs: 1 }],
      runs: [{ run_id: 'air_x', group_id: 'p.m.0002', doc_ref: 'p.m.0002.0003-T', kind: 'qa_answer', node_key: 'gn_b', card_name: '작업 B', item_seq: 3 }] }))
    const project = { id: 'p', name: 'Alpha', groups: [{ id: 'p.m', name: 'M', flows: [{ id: 'p.m.0002', name: 'Flow 2' }] }] }
    const stubs = { AccountMenu: true, GlobalSearch: true, NotificationAiDetailHost: true }
    const { wrapper } = await mountApp(DesignerHeader, { props: { notificationProjectId: 'p', notificationProject: project as never }, stubs })
    await settle(4)
    expect(apiFake.requests.some((request) => request.path === '/api/v1/ai-invoke/flow-activity' && request.query.project_id === 'p')).toBe(true)
    const bell = wrapper.get('[data-test="designer-header-notifications"]')
    expect(bell.find('[data-test="designer-header-ai-progress"]').exists()).toBe(true)
    expect(bell.attributes('aria-label')).toBe('알림 · 플로우에서 AI 실행 중')
  })

  it('the bell carries the progress mark and says so while an AI works; none otherwise', async () => {
    signedIn()
    apiFake.on('GET /api/v1/*', apiFake.ok({}))
    const stubs = { AccountMenu: true, GlobalSearch: true, NotificationAiDetailHost: true }
    const { wrapper } = await mountApp(DesignerHeader, { props: { flowActivity: { active: true, qaResponders: [] } }, stubs })
    const bell = wrapper.get('[data-test="designer-header-notifications"]')
    expect(bell.find('[data-test="designer-header-ai-progress"]').exists()).toBe(true)
    expect(bell.attributes('data-ai-running')).toBe('true')
    expect(bell.attributes('aria-label')).toBe('알림 · 플로우에서 AI 실행 중')
    await wrapper.setProps({ flowActivity: NO_FLOW_AI_ACTIVITY })
    expect(wrapper.find('[data-test="designer-header-ai-progress"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-header-notifications"]').attributes('aria-label')).toBe('알림')
  })
})
