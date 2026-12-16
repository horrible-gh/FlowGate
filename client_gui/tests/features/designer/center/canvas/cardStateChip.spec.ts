import { describe, expect, it } from 'vitest'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import { cardStateView, type CardRunFacts } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'

const run = (status: string | null, fields: Partial<CardRunFacts> = {}): CardRunFacts => ({ status, ...fields })
const idle = { runningExecutionCount: 0, requestedExecutionCount: 0 }

const nodeRun = (status: string, fields: Partial<FlowGraphNodeRun> = {}): FlowGraphNodeRun => ({ status, openedAt: null, finishedAt: null, resultDocId: null, ...fields })

function card(id: string, runFacts: FlowGraphNodeRun): FlowGraphNode {
  return {
    id,
    kind: 'plan',
    title: `카드 ${id}`,
    state: 'in_progress',
    docType: 'WP',
    x: 0,
    y: 0,
    definition: { nodeType: 'document', docType: 'WP', paletteItemId: null, label: id, assignee: null },
    nodeRun: runFacts,
  }
}

const mountCard = (id: string, data: FlowGateNodeData) =>
  mountApp(FlowNodeCard, { props: { id, data }, stubs: commonStubs }).then(({ wrapper }) => wrapper)

describe('the card state on the Canvas card', () => {
  const graph: FlowGraph = {
    flowId: 'p.ui.0083',
    nodes: [
      card('gn_ai', nodeRun('open', { stage: 'result', runningExecutionCount: 1, requestedExecutionCount: 0 })),
      card('gn_person', nodeRun('open', { stage: null, runningExecutionCount: 0, requestedExecutionCount: 0 })),
      card('gn_none', nodeRun('open', { stage: 'result', dispatchErrorCode: 'no_result', runningExecutionCount: 0, requestedExecutionCount: 0 })),
    ],
    edges: [],
    ownership: 'graph',
    viewMode: 'revision',
  }

  it('carries its own state on each card and does not call the waiting card working', () => {
    const data = Object.fromEntries(toVueFlowNodes(graph, null).map((node) => [node.id, node.data])) as Record<string, FlowGateNodeData>
    expect(data.gn_ai.cardState?.key).toBe('writing_result')
    expect(data.gn_person.cardState?.key).toBe('waiting_writer')
    expect(data.gn_none.cardState?.key).toBe('no_result')
  })

  it('retains the role of manual writing and never offers approval', async () => {
    const facts = nodeRun('review', {
      awaitingApproval: true,
      waitReason: { code: 'manual_write_wait', role: 'instruction', stage: 'instruction', seq: 0, detail: null },
    })
    const scenario: FlowGraph = { ...graph, nodes: [card('gn_manual', facts)] }
    const data = toVueFlowNodes(scenario, null, new Map(), { canApprove: true })[0].data
    expect(data.cardState).toMatchObject({ key: 'manual_write_wait', approvable: false, tone: 'neutral' })
    expect(data.approvable).not.toBe(true)
    const wrapper = await mountCard('gn_manual', data)
    expect(wrapper.get('[data-test="designer-canvas-node-card-state"]').attributes('title')).toContain('지시서 작성 대기')
    expect(wrapper.find('[data-test="designer-canvas-node-approve"]').exists()).toBe(false)
  })

  it('draws the waiting chip as the clock with its words, never the spinning mark', async () => {
    const data: FlowGateNodeData = { kind: 'plan', title: '카드', state: 'in_progress', selected: false, cardState: cardStateView(run('open', idle))! }
    const waiting = await mountCard('gn_person', data)
    const chip = waiting.get('[data-test="designer-canvas-node-card-state"]')
    expect(chip.attributes('data-state')).toBe('waiting_writer')
    expect(chip.attributes('data-phase')).toBe('awaiting')
    expect(chip.attributes('title')).toBe('작성 대기')
    expect(chip.find('svg.is-spinning').exists()).toBe(false)
    const working: FlowGateNodeData = { ...data, cardState: cardStateView(run('open', { stage: 'result', runningExecutionCount: 1 }))! }
    const writing = await mountCard('gn_ai', working)
    expect(writing.get('[data-test="designer-canvas-node-card-state"] svg').classes()).not.toContain('is-spinning')
    expect(writing.get('[data-test="designer-canvas-node-card-state"]').classes()).toContain('flow-node-state--warning')
  })
})
