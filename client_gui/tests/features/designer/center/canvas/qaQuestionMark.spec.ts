// The card [Q] and the card state split "AI 답변 중" (an AI holds the question) from "사람 답 대기" (a person's turn); an
// older server keeps the single word. The Canvas card data carries whose turn the [Q] is, and the [Q] mark is drawn blue
// for an AI and orange for a person.
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import { cardStateView, type CardRunFacts } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'

const idle = { runningExecutionCount: 0, requestedExecutionCount: 0 }

describe('the card [Q] and its state words', () => {
  const run = (status: string, fields: Partial<CardRunFacts> = {}): CardRunFacts => ({ status, ...fields })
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
  ] as const)('a card state for %s', (_label, facts, expected) => {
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

  it('the [Q] mark: blue pulsing for an AI, orange for a person, its tooltip led by the turn', async () => {
    const base: FlowGateNodeData = { kind: 'task', title: '카드', state: 'in_progress', selected: false, question: true, questionWait: [{ seq: 1, state: 'dispatched', code: null, message: null }] }
    let { wrapper } = await mountApp(FlowNodeCard, { props: { id: 'gn_ai', data: { ...base, questionState: 'ai_answering' } }, stubs: { Handle: true } })
    let mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).toContain('is-ai')
    expect(mark.attributes('data-question-state')).toBe('ai_answering')
    expect(mark.attributes('title')!.startsWith('AI 답변 중')).toBe(true)
    wrapper.unmount()
    ;({ wrapper } = await mountApp(FlowNodeCard, { props: { id: 'gn_person', data: { ...base, questionState: 'awaiting_human' } }, stubs: { Handle: true } }))
    mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).toContain('is-human')
    expect(mark.attributes('title')!.startsWith('사람 답 대기')).toBe(true)
    wrapper.unmount()
    ;({ wrapper } = await mountApp(FlowNodeCard, { props: { id: 'gn_old', data: base }, stubs: { Handle: true } }))
    mark = wrapper.get('[data-test="designer-canvas-node-question-icon"]')
    expect(mark.classes()).not.toContain('is-ai')
    expect(mark.classes()).not.toContain('is-human')
    expect(mark.attributes('data-question-state')).toBeUndefined()
  })
})
