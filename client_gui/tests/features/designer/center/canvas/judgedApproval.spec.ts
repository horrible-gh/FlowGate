import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { HEADER_GLYPHS, flowNodeHeaderIcon } from '@/features/palette/flowNodeKinds'
import { cardStateView } from '@/features/designer/center/graph/cardStateView'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { exhaustedUpstream } from '@/features/designer/inspector/inspectorTarget'
import { toFlowRun } from '@/features/project/flowRunApi'

// A test card the server approved itself, because its review AI ended after every case was judged: an ordinary approval
// (the green check, no warning), told apart in its hover title alone.
const JUDGED = { doc_id: 'p.m.0001.0003-TS', revision_no: 0 }
const TITLES = {
  ko: '완료 · 판정이 모두 끝나 서버가 승인함',
  en: 'Done · every case was judged, approved by the server',
  ja: '完了 · 判定がすべて終わり、サーバーが承認しました',
} as const

function runNode(extra: Record<string, unknown>) {
  const run = toFlowRun({ run_id: 'run-1', status: 'running', node_runs: [{ node_key: 'ts', status: 'done', ...extra }] })
  return run!.nodeRuns![0]!
}

async function mountCard(nodeRun: ReturnType<typeof runNode>, locale: keyof typeof TITLES) {
  const { wrapper } = await mountApp(FlowNodeCard, {
    props: { id: 'ts', data: { kind: 'test', title: 'T', selected: false, state: null, cardState: cardStateView(nodeRun) } as any },
    stubs: { Handle: true },
    locale,
  })
  return wrapper
}

describe('approval by the server once every case was judged', () => {
  it.each(['ko', 'en', 'ja'] as const)('shows the green check and says so in the hover title only (%s)', async (locale) => {
    const wrapper = await mountCard(runNode({ judged_approval: JUDGED, review_exhaustion_approval: null }), locale)

    const icon = wrapper.get('[data-test="designer-canvas-node-card-state"]')
    expect(icon.attributes('title')).toBe(TITLES[locale])
    expect(icon.classes()).toContain('flow-node-state--success')
    expect(icon.get('path').attributes('d')).toBe(HEADER_GLYPHS.check)
    expect(wrapper.find('[data-test="designer-canvas-node-flags"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain(TITLES[locale].split(' · ')[1])
  })

  it('leaves the title of a reviewed approval as it was', async () => {
    const wrapper = await mountCard(runNode({ judged_approval: null }), 'ko')

    expect(wrapper.get('[data-test="designer-canvas-node-card-state"]').attributes('title')).toBe('완료')
  })

  it('is an ordinary approval: no warning tone, and no notice on the cards after it', () => {
    const nodeRun = runNode({ judged_approval: JUDGED })
    const state = cardStateView(nodeRun)!
    expect([state.key, state.phase, state.tone]).toEqual(['approved', 'approved', 'success'])
    expect(flowNodeHeaderIcon(state)).toEqual({ path: HEADER_GLYPHS.check, tone: 'success' })

    const node = (id: string, run: unknown) => ({
      id, kind: 'test', title: id, docType: 'TS', x: 0, y: 0, nodeRun: run,
      definition: { nodeType: 'document', docType: 'TS', paletteItemId: null, label: id, assignee: null },
    })
    const graph = {
      flowId: 'p.m.0001',
      nodes: [node('ts', nodeRun), node('gate', null)],
      edges: [{ id: 'e1', source: 'ts', target: 'gate', edgeClass: 'execution' }],
    } as unknown as FlowGraph
    expect(exhaustedUpstream(graph, 'gate')).toEqual([])
  })
})
