import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { cardStateView } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { exhaustedUpstream } from '@/features/designer/inspector/inspectorTarget'
import { toFlowRun } from '@/features/project/flowRunApi'

// A test card whose review ended with broken cases left looks like any other card: its title and the state icon only.
// The state and the number of broken cases are told by the icon's tooltip.
const STOPPED = {
  status: 'review', awaiting_approval: true, left_broken: 2,
  intervention: { kind: 'needs_intervention', reason: 'review_not_passed:cases_left_broken' },
}
const WENT_ON = { status: 'done', left_broken: null, review_exhaustion_approval: { review_count: 1, revision_no: 0, left_broken: 2 } }

function runNode(extra: Record<string, unknown>) {
  return toFlowRun({ run_id: 'run-1', status: 'running', node_runs: [{ node_key: 'ts', ...extra }] })!.nodeRuns![0]!
}

async function mountCard(extra: Record<string, unknown>) {
  const { wrapper } = await mountApp(FlowNodeCard, {
    props: { id: 'ts', data: { kind: 'test', title: 'Screen test', selected: false, state: null, cardState: cardStateView(runNode(extra)) } as any },
    stubs: { Handle: true },
    locale: 'ko',
  })
  return wrapper
}

describe('broken cases left on a test card', () => {
  it.each([
    ['stopped', STOPPED, '미승인 · 불량 2'],
    ['went on', WENT_ON, '미검수 승인 · 불량 2'],
  ] as const)('adds no text and no frame to a card that %s, only the tooltip of its state icon', async (_label, extra, text) => {
    const wrapper = await mountCard(extra)
    const plain = await mountCard({ status: 'done' })
    const card = wrapper.get('[data-test="designer-canvas-node"]')

    expect(wrapper.get('.flow-node-body').text()).toBe('Screen test')
    expect(card.text()).not.toContain(text)
    expect(card.classes()).toEqual(plain.get('[data-test="designer-canvas-node"]').classes())
    expect(wrapper.get('[data-test="designer-canvas-node-card-state"]').attributes('title')).toBe(text)
  })

  it('hands the count of a card that went on to the confirm card after it', () => {
    const node = (id: string, run: unknown) => ({
      id, kind: 'test', title: id, docType: 'TS', x: 0, y: 0, nodeRun: run,
      definition: { nodeType: 'document', docType: 'TS', paletteItemId: null, label: id, assignee: null },
    })
    const graph = {
      flowId: 'p.m.0001',
      nodes: [node('ts', runNode(WENT_ON)), node('gate', null)],
      edges: [{ id: 'e1', source: 'ts', target: 'gate', edgeClass: 'execution' }],
    } as unknown as FlowGraph

    expect(exhaustedUpstream(graph, 'gate').map((card) => card.leftBroken)).toEqual([2])
  })
})
