import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { cardStateView } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { exhaustedUpstream } from '@/features/designer/inspector/inspectorTarget'
import { toFlowRun } from '@/features/project/flowRunApi'

// A test card whose review ended with broken cases left: the card says in its body that it stopped (red) or went on
// without passing its review (amber), and how many broken cases there are.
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
    ['stopped', STOPPED, '미승인 · 불량 2', true],
    ['went on', WENT_ON, '미검수 승인 · 불량 2', false],
  ] as const)('writes the state and the count on a card that %s', async (_label, extra, text, stopped) => {
    const wrapper = await mountCard(extra)

    expect(wrapper.get('[data-test="designer-canvas-node-broken"]').text()).toBe(text)
    expect(wrapper.get('[data-test="designer-canvas-node-card-state"]').attributes('title')).toBe(text)
    expect(wrapper.get('[data-test="designer-canvas-node"]').classes('is-stopped')).toBe(stopped)
  })

  it('writes nothing on a card without a broken case', async () => {
    const wrapper = await mountCard({ status: 'done', left_broken: null, review_exhaustion_approval: { review_count: 1, left_broken: null } })

    expect(wrapper.find('[data-test="designer-canvas-node-broken"]').exists()).toBe(false)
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
