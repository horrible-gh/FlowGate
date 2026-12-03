/**
 * F57-3 (0057 0001-R 4.3.2, 7장 Q-5 ~ Q-10) — the screen while an AI holds a card's question ("Q 답변 중"):
 *
 * - Q-5: the band line "실행 중 · Q 답변 중" beside the run buttons while the server says `qa_responding` (an idle run whose
 *   question an AI holds included), nothing in any other state; its tooltip names the cards (`qa_responders[].label`).
 * - Q-6: 다음 단계 / 전체 실행 (idle) and 재개 (paused) wait while an AI holds a question (the server refuses them too).
 * - Q-7: a running run whose question an AI answers keeps 일시정지 / 중지.
 * - Q-8: the stop notice (toast · result window) is not opened while an AI holds the question, only once it is a
 *   person's turn — even when the run read flips with the same event sequence.
 * - Q-7: an idle run an AI answers for offers 일시정지 / 중지 too (`runButtonPhase`; the server takes them for it).
 * - Q-9: the bell's progress mark while an AI works in a Flow of the project (open or not: the project-wide read
 *   `/ai-invoke/flow-activity`), and the run tab's "<card name> · Q 답변" rows.
 * - Q-10: the card [Q] and the card state split into "AI 답변 중" / "사람 답 대기"; an older server keeps the single word.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import { createRunResultWatch, watchedRun } from '@/features/ai/runResult/runResultWatch'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import { cardStateView, type CardRunFacts } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'
import {
  ALL_MENU_TARGETS,
  isMenuCommandEnabled,
  runBandTone,
  runBandView,
  runButtonPhase,
  runCommandHold,
  runPhaseOf,
  type DesignerMenuTargets,
} from '@/features/designer/top/designerTop'
import DesignerHeader from '@/features/designer/top/DesignerHeader.vue'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import NotificationRunsTab from '@/features/designer/top/notifications/NotificationRunsTab.vue'
import { flowAiActivity, mergeFlowAiActivity, NO_FLOW_AI_ACTIVITY, runHasWorkingAi } from '@/features/designer/top/notifications/flowAiActivity'
import { normalizeFlowActivity } from '@/features/designer/top/notifications/notificationApi'
import { toQuestionState } from '@/features/project/flowCanvasApi'
import { toFlowRun, toQaResponders } from '@/features/project/flowRunApi'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import type { FlowQaResponder } from '@/features/project/types'

const getRequest = vi.hoisted(() => vi.fn(async () => ({ data: {} })))
vi.mock('@shared/api', async (original) => ({ ...await original<typeof import('@shared/api')>(), getRequest, postRequest: vi.fn() }))

registerAppMessages(i18n)

const held = (run: Parameters<typeof runCommandHold>[0]): DesignerMenuTargets => ({ ...ALL_MENU_TARGETS, runHold: runCommandHold(run) })

const responder = (over: Partial<FlowQaResponder> = {}): FlowQaResponder => ({
  label: '작업 A · Q 답변', nodeKey: 'gn_a', cardName: '작업 A', itemId: 11, seq: 1, docId: 'p.m.0001.0002-T',
  responderRunId: 'air_r1', providerId: 'aip_b', state: 'answering', ...over,
})

let wrapper: VueWrapper<any> | null = null
beforeEach(() => { i18n.global.locale.value = 'ko' })
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('Q-6 / Q-7 — the run commands while an AI holds a card\'s question', () => {
  it('Q-6: an idle run holds 다음 단계 / 전체 실행, a paused run holds 재개; 중지 of the paused run stays', () => {
    const idle = { status: 'idle', idleReason: 'needs_intervention', qaResponding: true }
    expect(runCommandHold(idle)).toBe(true)
    expect(isMenuCommandEnabled('run.next', 'idle', held(idle))).toBe(false)
    expect(isMenuCommandEnabled('run.all', 'idle', held(idle))).toBe(false)
    const paused = { status: 'paused', qaResponding: true }
    expect(runCommandHold(paused)).toBe(true)
    expect(isMenuCommandEnabled('run.resume', 'paused', held(paused))).toBe(false)
    expect(isMenuCommandEnabled('run.stop', 'paused', held(paused))).toBe(true)
    // released at once by the next read without it (a person's turn, or the answer came back)
    for (const status of ['idle', 'paused'] as const) {
      const after = { status, qaResponding: false }
      expect(runCommandHold(after)).toBe(false)
      expect(isMenuCommandEnabled(status === 'idle' ? 'run.all' : 'run.resume', status, held(after))).toBe(true)
    }
  })

  it('Q-7: a running run whose question an AI answers keeps 일시정지 / 중지 (never held, the phase stays running)', () => {
    const running = { status: 'running', qaResponding: true }
    expect(runCommandHold(running)).toBe(false)
    expect(runPhaseOf(running.status)).toBe('running')
    expect(isMenuCommandEnabled('run.pause', 'running', held(running))).toBe(true)
    expect(isMenuCommandEnabled('run.stop', 'running', held(running))).toBe(true)
    expect(runCommandHold({ status: 'stopping', qaResponding: true })).toBe(false)
  })

  it('Q-7: the Toolbar of a running run that answers a question shows 일시정지 / 중지 enabled and sends them', async () => {
    const band = runBandView({ status: 'running', mode: 'full', qaResponding: true })
    wrapper = mount(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, runBand: band, targets: held({ status: 'running', qaResponding: true }) }, global: { plugins: [i18n] } })
    const buttons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((b) => [b.attributes('data-command'), b.attributes('disabled') === undefined])).toEqual([['run.pause', true], ['run.stop', true]])
    for (const button of buttons) await button.trigger('click')
    expect(wrapper.emitted('command')).toEqual([['run.pause'], ['run.stop']])
  })

  it('Q-7: an idle run an AI answers for offers 일시정지 / 중지 (the running run\'s buttons); 다음 단계 / 전체 실행 are not offered', async () => {
    const run = { status: 'idle', idleReason: 'waiting_answer', qaResponding: true }
    expect(runButtonPhase(run)).toBe('running')
    expect(runPhaseOf(run.status)).toBe('idle')                                 // the band keeps the server's status
    for (const after of [{ status: 'idle', qaResponding: false }, { status: 'idle' }, { status: 'paused', qaResponding: true }, null]) {
      expect(runButtonPhase(after)).toBe(runPhaseOf(after?.status))             // a person's wait / older server / others: as before
    }
    wrapper = mount(DesignerToolbar, { props: { runPhase: runButtonPhase(run), density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) }, global: { plugins: [i18n] } })
    const buttons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((b) => [b.attributes('data-command'), b.attributes('disabled') === undefined])).toEqual([['run.pause', true], ['run.stop', true]])
    expect(wrapper.get('[data-test="designer-run-qa-band"]').text()).toBe('실행 중 · Q 답변 중')
    for (const button of buttons) await button.trigger('click')
    expect(wrapper.emitted('command')).toEqual([['run.pause'], ['run.stop']])
    expect(isMenuCommandEnabled('run.next', runButtonPhase(run), held(run))).toBe(false)
    expect(isMenuCommandEnabled('run.all', runButtonPhase(run), held(run))).toBe(false)
  })

  it('Q-6: the Toolbar of a paused run that answers a question keeps 재개 disabled', () => {
    const run = { status: 'paused', qaResponding: true }
    wrapper = mount(DesignerToolbar, { props: { runPhase: 'paused', density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) }, global: { plugins: [i18n] } })
    const resume = wrapper.get('[data-command="run.resume"]')
    expect(resume.attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-command="run.stop"]').attributes('disabled')).toBeUndefined()
  })
})

describe('Q-5 — the band line "실행 중 · Q 답변 중"', () => {
  it('runBandView tells it for idle / running / paused runs the server says an AI holds, never for a stopping run', () => {
    for (const status of ['idle', 'running', 'paused']) {
      const band = runBandView({ status, idleReason: status === 'idle' ? 'needs_intervention' : null, qaResponding: true, qaResponders: [responder(), responder({ itemId: 12, seq: 2 }), responder({ label: '작업 B · Q 답변', nodeKey: 'gn_b', itemId: 13 })] })!
      expect(band.qaResponding).toBe(true)
      expect(band.qaLabels).toEqual(['작업 A · Q 답변', '작업 B · Q 답변'])
      expect(runBandTone(band)).toBe('info')                                   // a working run's colour
    }
    expect(runBandView({ status: 'stopping', qaResponding: true })!.qaResponding).toBe(false)
    for (const qaResponding of [false, undefined]) {
      const band = runBandView({ status: 'idle', idleReason: 'needs_intervention', qaResponding })!
      expect(band.qaResponding).toBe(false)
      expect(band.qaLabels).toEqual([])
      expect(runBandTone(band)).toBe('warning')                                // a person's wait, as before
    }
  })

  it('the Toolbar draws the line only while an AI holds a question, with the cards in its tooltip', () => {
    const run = { status: 'idle', idleReason: 'needs_intervention', qaResponding: true, qaResponders: [responder()] }
    wrapper = mount(DesignerToolbar, { props: { runPhase: 'idle', density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) }, global: { plugins: [i18n] } })
    const line = wrapper.get('[data-test="designer-run-qa-band"]')
    expect(line.attributes('role')).toBe('status')
    expect(line.text()).toBe('실행 중 · Q 답변 중')
    expect(line.attributes('title')).toBe('Q 답변: 작업 A · Q 답변')
    // Q-6 on screen: 다음 단계 / 전체 실행 wait beside it
    expect(wrapper.findAll('[data-test="designer-tool-run"]').map((b) => b.attributes('disabled') !== undefined)).toEqual([true, true])
  })

  it('no line for a person\'s wait, an older server, a stopping run or without a work target', async () => {
    for (const run of [{ status: 'idle', idleReason: 'needs_intervention', qaResponding: false }, { status: 'idle', idleReason: 'needs_intervention' }, { status: 'stopping', qaResponding: true }]) {
      wrapper = mount(DesignerToolbar, { props: { runPhase: runPhaseOf(run.status), density: 'normal', zoom: 100, runBand: runBandView(run) }, global: { plugins: [i18n] } })
      expect(wrapper.find('[data-test="designer-run-qa-band"]').exists()).toBe(false)
      expect(wrapper.find('[role="status"]').exists()).toBe(false)
      wrapper.unmount()
    }
    wrapper = mount(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, disabled: true, runBand: runBandView({ status: 'running', qaResponding: true }) }, global: { plugins: [i18n] } })
    expect(wrapper.find('[data-test="designer-run-qa-band"]').exists()).toBe(false)
  })

  it('the line has words in ko / en / ja', async () => {
    const run = { status: 'running', qaResponding: true }
    for (const [locale, words] of [['en', 'Running · Answering Q'], ['ja', '実行中 · Q回答中']] as const) {
      i18n.global.locale.value = locale
      wrapper = mount(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, runBand: runBandView(run) }, global: { plugins: [i18n] } })
      expect(wrapper.get('[data-test="designer-run-qa-band"]').text()).toBe(words)
      wrapper.unmount()
    }
    wrapper = null
  })
})

describe('the run read carries the new fields (F57-2\'s API)', () => {
  const block = (extra: Record<string, unknown> = {}) => ({
    run_id: 'run_1', flow_id: 'f', revision_no: 1, status: 'running', mode: 'full', open_node_keys: ['gn_a'], last_event_seq: 17, ...extra,
  })

  it('qa_responders: kept only when sent, entries without a label or card left out', () => {
    const run = toFlowRun(block({
      qa_responding: true,
      qa_responders: [
        { label: '작업 A · Q 답변', node_key: 'gn_a', card_name: '작업 A', item_id: 11, seq: 1, doc_id: 'd1', responder_run_id: 'air_r1', provider_id: 'aip_b', state: 'answering' },
        { label: '작업 B · Q 답변', node_key: 'gn_b', card_name: '작업 B', item_id: 12, seq: 2, doc_id: 'd2', responder_run_id: null, provider_id: null, state: 'retry_wait' },
        { label: '', node_key: 'gn_c' }, { label: 'x' }, 'junk',
      ],
    }))!
    expect(run.qaResponders).toEqual([
      responder({ docId: 'd1' }),
      responder({ label: '작업 B · Q 답변', nodeKey: 'gn_b', cardName: '작업 B', itemId: 12, seq: 2, docId: 'd2', responderRunId: null, providerId: null, state: 'retry_wait' }),
    ])
    expect('qaResponders' in toFlowRun(block())!).toBe(false)                   // an older server: not told
    expect(toQaResponders('nope')).toEqual([])
  })

  it('node_runs[].question_state: ai_answering / awaiting_human, anything else null, absent when not sent', () => {
    const run = toFlowRun(block({ node_runs: [
      { node_key: 'gn_a', status: 'open', question: true, question_state: 'ai_answering' },
      { node_key: 'gn_b', status: 'open', question: true, question_state: 'awaiting_human' },
      { node_key: 'gn_c', status: 'open', question: false, question_state: null },
      { node_key: 'gn_d', status: 'open', question: true },
    ] }))!
    expect(run.nodeRuns!.map((n) => n.questionState)).toEqual(['ai_answering', 'awaiting_human', null, undefined])
    expect('questionState' in run.nodeRuns![3]).toBe(false)
    expect(toQuestionState('something')).toBeNull()
  })
})

describe('Q-8 — the stop notice waits while an AI holds the question', () => {
  const waiting = (over: Record<string, unknown> = {}) => toFlowCommandResult({
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', started_at: '2026-12-01T00:00:00.000+00:00',
    ended_at: '2026-12-01T00:00:00.100+00:00', ended: true, end_seq: 7, continues: true, state: 'waiting',
    idle_reason: 'needs_intervention', next_state: 'needs_intervention', counts: { done: 0, failed: 0, waiting: 1 },
    nodes: [{ node_key: 'gn_a', title: '작업 A', doc_type: 'T', status: 'open', outcome: 'waiting', stage: 'result', reason: null, detail: null }],
    failure: null, failures: [], blocking: [], roles: { instruction: [], execution: [], review: [] }, message_count: 0, messages: [],
    ...over,
  })

  it('watchedRun: an idle run an AI holds is not "ended"; any other run is as it is', () => {
    expect(watchedRun({ runId: 'r', status: 'idle', qaResponding: true }).status).not.toBe('idle')
    expect(watchedRun({ runId: 'r', status: 'idle', qaResponding: false }).status).toBe('idle')
    expect(watchedRun({ runId: 'r', status: 'idle' }).status).toBe('idle')
    expect(watchedRun({ runId: 'r', status: 'running', qaResponding: true }).status).toBe('running')
  })

  it('no read, toast or window while an AI holds it; told once it is a person\'s turn, at the same sequence', async () => {
    const load = vi.fn(async () => waiting())
    const tell = vi.fn()
    const watch = createRunResultWatch({ load, tell })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 7, qaResponding: true })
    await flushPromises()
    expect(load).not.toHaveBeenCalled()
    expect(tell).not.toHaveBeenCalled()
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])                           // still watched
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 7, qaResponding: false })   // stopped: a person's turn
    await flushPromises()
    expect(load).toHaveBeenCalledTimes(1)
    expect(tell).toHaveBeenCalledTimes(1)
  })

  it('a running run that answers (the server keeps it running) opens nothing; its later real end does', async () => {
    const load = vi.fn(async () => waiting({ state: 'completed', idle_reason: 'completed', next_state: 'completed', continues: false }))
    const watch = createRunResultWatch({ load })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'running', lastEventSeq: 6, qaResponding: true })
    await flushPromises()
    expect(load).not.toHaveBeenCalled()
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 9, qaResponding: false })
    await flushPromises()
    expect(watch.state.resultOpen).toBe(true)
  })

  it('an AI taking the question while its read is on the wire tells nothing; the next person\'s turn does', async () => {
    let answer!: (value: ReturnType<typeof waiting>) => void
    const load = vi.fn(() => new Promise<ReturnType<typeof waiting>>((resolve) => { answer = resolve }))
    const tell = vi.fn()
    const watch = createRunResultWatch({ load, tell })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 7 })
    expect(load).toHaveBeenCalledTimes(1)
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 7, qaResponding: true })
    answer(waiting())
    await flushPromises()
    expect(tell).not.toHaveBeenCalled()
    load.mockImplementation(async () => waiting())
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 7, qaResponding: false })
    await flushPromises()
    expect(load).toHaveBeenCalledTimes(2)
    expect(tell).toHaveBeenCalledTimes(1)
  })
})

describe('Q-10 — the card [Q]: "AI 답변 중" / "사람 답 대기"', () => {
  const run = (status: string, fields: Partial<CardRunFacts> = {}): CardRunFacts => ({ status, ...fields })
  const idle = { runningExecutionCount: 0, requestedExecutionCount: 0 }
  const row = (facts: CardRunFacts) => {
    const view = cardStateView(facts)
    return view ? [view.key, view.phase, view.tone] : null
  }

  it.each([
    ['an AI holds it', run('open', { stage: 'result', question: true, questionState: 'ai_answering', ...idle }), ['answering_ai', 'working', 'info']],
    ['a person\'s turn', run('open', { stage: 'result', question: true, questionState: 'awaiting_human', ...idle }), ['waiting_human_answer', 'awaiting', 'warning']],
    ['an older server (not told)', run('open', { stage: 'result', question: true, ...idle }), ['waiting_answer', 'awaiting', 'neutral']],
    ['a manual write wait with an AI-held question', run('open', { question: true, questionState: 'ai_answering', waitReason: { code: 'manual_write_wait', role: 'result' } }), ['answering_ai', 'working', 'info']],
    ['a review card whose rework AI asked', run('review', { awaitingApproval: false, nodeRunning: false, question: true, questionState: 'ai_answering' }), ['answering_ai', 'working', 'info']],
    ['a review card, the question a person\'s', run('review', { awaitingApproval: false, nodeRunning: false, question: true, questionState: 'awaiting_human' }), ['waiting_human_answer', 'awaiting', 'warning']],
    ['a review card without the word', run('review', { awaitingApproval: false, nodeRunning: false, question: true }), ['waiting', 'awaiting', 'neutral']],
    ['the card\'s AI works again (answered)', run('open', { stage: 'result', question: false, questionState: null, runningExecutionCount: 1 }), ['writing_result', 'working', 'info']],
  ] as const)('%s', (_label, facts, expected) => {
    expect(row(facts)).toEqual(expected)
  })

  it('both words exist in ko / en / ja (no new option)', () => {
    expect(ko.designer.center.card_states).toMatchObject({ answering_ai: 'AI 답변 중', waiting_human_answer: '사람 답 대기' })
    for (const messages of [en, ja]) {
      expect(typeof messages.designer.center.card_states.answering_ai).toBe('string')
      expect(typeof messages.designer.center.card_states.waiting_human_answer).toBe('string')
    }
  })

  const nodeRun = (fields: Partial<FlowGraphNodeRun>): FlowGraphNodeRun => ({ status: 'open', openedAt: null, finishedAt: null, resultDocId: null, ...fields })
  const card = (id: string, facts: FlowGraphNodeRun): FlowGraphNode => ({
    id, kind: 'task', title: `카드 ${id}`, state: 'in_progress', docType: 'T', x: 0, y: 0,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: id, assignee: null }, nodeRun: facts,
  })

  it('the Canvas card data carries whose turn the [Q] is', () => {
    const graph: FlowGraph = {
      flowId: 'p.ui.f57', ownership: 'graph', viewMode: 'revision', edges: [],
      nodes: [
        card('gn_ai', nodeRun({ stage: 'result', question: true, questionState: 'ai_answering', questionWait: [{ seq: 1, state: 'dispatched', code: null, message: null }], ...idle })),
        card('gn_person', nodeRun({ stage: 'result', question: true, questionState: 'awaiting_human', questionWait: [{ seq: 2, state: 'user_decision', code: 'stopped_by_user', message: null }], ...idle })),
        card('gn_old', nodeRun({ stage: 'result', question: true, ...idle })),
      ],
    }
    const data = Object.fromEntries(toVueFlowNodes(graph, null).map((node) => [node.id, node.data])) as Record<string, FlowGateNodeData>
    expect([data.gn_ai.questionState, data.gn_person.questionState, data.gn_old.questionState]).toEqual(['ai_answering', 'awaiting_human', undefined])
    expect([data.gn_ai.cardState?.key, data.gn_person.cardState?.key, data.gn_old.cardState?.key]).toEqual(['answering_ai', 'waiting_human_answer', 'waiting_answer'])
  })

  it('the [Q] mark: blue pulsing for an AI, orange for a person, its tooltip led by the turn', () => {
    const base: FlowGateNodeData = { kind: 'task', title: '카드', state: 'in_progress', selected: false, question: true, questionWait: [{ seq: 1, state: 'dispatched', code: null, message: null }] }
    wrapper = mount(FlowNodeCard, { props: { id: 'gn_ai', data: { ...base, questionState: 'ai_answering' } }, global: { plugins: [i18n], stubs: { Handle: true } } })
    let mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).toContain('is-ai')
    expect(mark.attributes('data-question-state')).toBe('ai_answering')
    expect(mark.attributes('title')!.startsWith('AI 답변 중')).toBe(true)
    wrapper.unmount()
    wrapper = mount(FlowNodeCard, { props: { id: 'gn_person', data: { ...base, questionState: 'awaiting_human' } }, global: { plugins: [i18n], stubs: { Handle: true } } })
    mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).toContain('is-human')
    expect(mark.attributes('title')!.startsWith('사람 답 대기')).toBe(true)
    wrapper.unmount()
    wrapper = mount(FlowNodeCard, { props: { id: 'gn_old', data: base }, global: { plugins: [i18n], stubs: { Handle: true } } })
    mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).not.toContain('is-ai')
    expect(mark.classes()).not.toContain('is-human')
    expect(mark.attributes('data-question-state')).toBeUndefined()
  })
})

describe('Q-9 — the bell: progress mark and the run tab\'s Q-answer AIs', () => {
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

  it('the run tab lists each Q-answer AI as "<card name> · Q 답변" with its Flow and state, for anyone who reads the run', async () => {
    const qaRows = [
      { ...responder(), key: 'f1:11', flowId: 'f1', flowName: 'Flow 1' },
      { ...responder({ itemId: 12, seq: 2, state: 'retry_wait', responderRunId: null, docId: null }), key: 'f1:12', flowId: 'f1', flowName: 'Flow 1' },
    ]
    wrapper = mount(NotificationRunsTab, { props: { rows: [], projectName: 'Alpha', busy: [], qaRows }, global: { plugins: [i18n] } })
    const items = wrapper.findAll('[data-test="notification-qa-responder"]')
    expect(items.map((item) => item.get('[data-test="notification-qa-responder-label"]').text())).toEqual(['작업 A · Q 답변', '작업 A · Q 답변'])
    expect(items.map((item) => item.get('[data-test="notification-qa-responder-state"]').text())).toEqual(['답변 중', '다시 시도 대기'])
    expect(items[0].text()).toContain('Flow 1')
    expect(wrapper.text()).not.toContain(i18n.global.t('gui.designer.top.notifications.empty_runs'))
    await items[0].get('[data-test="notification-qa-responder-open"]').trigger('click')
    expect(wrapper.emitted('open-document')).toEqual([['p.m.0001.0002-T']])
    expect(items[1].get('[data-test="notification-qa-responder-open"]').attributes('disabled')).toBeDefined()
  })

  it('the project-wide read: Flows with a live AI and the live responders with their card ("<card name> · Q 답변")', () => {
    const read = normalizeFlowActivity({ ok: true, flows: [{ group_id: 'f2', ai_runs: 2 }, { group_id: 'f9', ai_runs: 0 }, { ai_runs: 1 }],
      runs: [{ run_id: 'air_x', group_id: 'f2', doc_ref: 'p.m.0002.0003-T', kind: 'qa_answer', node_key: 'gn_b', card_name: '작업 B', item_seq: 3 },
        { run_id: 'air_y', group_id: 'f2', doc_ref: 'p.m.0002.0004-T', kind: 'qa_answer', node_key: null, card_name: null, item_seq: 1 },
        { group_id: 'f2', kind: 'qa_answer' }] })
    expect(read.flows).toEqual([{ flowId: 'f2', aiRuns: 2 }])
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
    getRequest.mockImplementation((async (url: string) => (url === '/api/v1/ai-invoke/flow-activity'
      ? { data: { ok: true, flows: [{ group_id: 'p.m.0002', ai_runs: 1 }],
        runs: [{ run_id: 'air_x', group_id: 'p.m.0002', doc_ref: 'p.m.0002.0003-T', kind: 'qa_answer', node_key: 'gn_b', card_name: '작업 B', item_seq: 3 }] } }
      : { data: {} })) as never)
    const project = { id: 'p', name: 'Alpha', groups: [{ id: 'p.m', name: 'M', flows: [{ id: 'p.m.0002', name: 'Flow 2' }] }] }
    const stubs = { AccountMenu: true, GlobalSearch: true, NotificationAiDetailHost: true }
    wrapper = mount(DesignerHeader, { props: { notificationProjectId: 'p', notificationProject: project as never }, global: { plugins: [i18n], stubs } })
    for (let i = 0; i < 4; i += 1) await flushPromises()
    expect(getRequest).toHaveBeenCalledWith('/api/v1/ai-invoke/flow-activity', { project_id: 'p' }, { background: true })
    const bell = wrapper.get('[data-test="designer-header-notifications"]')
    expect(bell.find('[data-test="designer-header-ai-progress"]').exists()).toBe(true)
    expect(bell.attributes('aria-label')).toBe('알림 · 플로우에서 AI 실행 중')
    getRequest.mockImplementation((async () => ({ data: {} })) as never)
  })

  it('the bell carries the progress mark and says so while an AI works; none otherwise', async () => {
    const stubs = { AccountMenu: true, GlobalSearch: true, NotificationAiDetailHost: true }
    wrapper = mount(DesignerHeader, { props: { flowActivity: { active: true, qaResponders: [] } }, global: { plugins: [i18n], stubs } })
    const bell = wrapper.get('[data-test="designer-header-notifications"]')
    expect(bell.find('[data-test="designer-header-ai-progress"]').exists()).toBe(true)
    expect(bell.attributes('data-ai-running')).toBe('true')
    expect(bell.attributes('aria-label')).toBe('알림 · 플로우에서 AI 실행 중')
    await wrapper.setProps({ flowActivity: NO_FLOW_AI_ACTIVITY })
    expect(wrapper.find('[data-test="designer-header-ai-progress"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-header-notifications"]').attributes('aria-label')).toBe('알림')
  })
})
