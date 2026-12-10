import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import { measuredCanvas } from '@testkit/seed/features/designer/center/canvasScreen'
import { graphOf } from '@testkit/seed/features/designer/center/canvas/lineBandGraphs'
import { settle } from '@testkit/time/settle'
import FlowCanvas from '@/features/designer/center/canvas/FlowCanvas.vue'
import FlowEdgePath from '@/features/designer/center/canvas/FlowEdgePath.vue'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { routeEdges, splitDrawing } from '@/features/designer/center/canvas/edgeRouting'
import { LINE_COLORS, isJoinNode } from '@/features/designer/center/canvas/lineBands'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'

const edge = async (props: Record<string, unknown>) => {
  const { wrapper } = await mountApp(FlowEdgePath, { props: { id: 'e', sourceX: 0, sourceY: 0, targetX: 100, targetY: 0, ...props } })
  return wrapper
}

describe('lines on the Canvas', () => {
  beforeEach(() => {
    measuredCanvas()
  })

  it('writes no line band, name or branch over a card on the Canvas, and no join card note', async () => {
    const { wrapper } = await mountApp(FlowCanvas, {
      props: { flowId: 'f1', flowName: 'F1', graph: graphOf(), viewport: null, selectedNodeId: null, sample: false },
    })
    await settle(6)
    expect(wrapper.find('.vue-flow__node[data-id="C"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-canvas-line-band"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas-line-name"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas-line-branch"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas-join-needed"]').exists()).toBe(false)
  })

  it('draws a line arrow in its color with no band under it, and line 1 as before', async () => {
    const line2 = (await edge({ lineColor: LINE_COLORS[0], lineNo: 2, targetState: 'done' })).get('[data-test="designer-canvas-edge"]')
    expect(line2.classes()).toEqual(expect.arrayContaining(['has-line-color', 'flow-edge-progressed']))
    expect(line2.attributes('style')).toContain(LINE_COLORS[0])
    expect(line2.attributes('data-line-no')).toBe('2')
    expect(line2.find('[data-test="designer-canvas-edge-line"]').exists()).toBe(false)
    const line1 = (await edge({ targetState: 'in_progress' })).get('[data-test="designer-canvas-edge"]')
    expect(line1.classes()).not.toContain('has-line-color')
    expect(line1.classes()).toContain('flow-edge-running')
    expect(line1.attributes('style')).toBeUndefined()
  })

  it('draws the trunk the branch arrows share neutral and the own part of each arrow in its line color', async () => {
    const rect = (x: number, y: number) => ({ x, y, width: 176, height: 108 })
    const nodes = new Map([['R', rect(0, 0)], ['A', rect(260, 0)], ['B', rect(260, 140)], ['C', rect(260, 280)], ['D', rect(260, 420)]])
    const routes = routeEdges(['A', 'B', 'C', 'D'].map((t) => ({ id: `R-${t}`, source: 'R', target: t })), nodes)
    const lower = routes.get('R-D')!
    expect(lower.shared?.length).toBe(lower.points.length - 1)
    expect(lower.shared).toContain(true)
    expect(lower.shared?.[lower.shared.length - 1]).toBe(false)
    const parts = splitDrawing(lower)
    expect(parts.own).not.toBe('')
    expect(parts.shared).not.toBe('')
    const routed = (extra: Record<string, unknown>) => edge({ id: 'R-D', sourceX: 0, sourceY: 0, targetX: 0, targetY: 0, routedEdge: lower, ...extra })
    const colored = await routed({ lineColor: LINE_COLORS[2], lineNo: 4 })
    expect(colored.get('[data-test="designer-canvas-edge-shared"]').attributes('d')).toBe(parts.shared)
    expect(colored.get('[data-test="designer-canvas-edge-path"]').attributes('d')).toBe(parts.own)
    // Line 1 keeps one path in the run state colors, shared or not.
    const plain = await routed({})
    expect(plain.find('[data-test="designer-canvas-edge-shared"]').exists()).toBe(false)
  })

  it('draws a join card with its own shape and name, and no line color on a card on a line', async () => {
    const nodes = toVueFlowNodes(graphOf(), null)
    const card = (id: string) =>
      mountApp(FlowNodeCard, { props: { id, data: nodes.find((n) => n.id === id)!.data }, stubs: commonStubs }).then(({ wrapper }) => wrapper)
    const joinCard = await card('J')
    const join = joinCard.get('[data-test="designer-canvas-node"]')
    expect(join.classes()).toContain('is-join')
    expect(join.attributes('data-kind')).toBe('join')
    expect(joinCard.get('[data-test="designer-canvas-node-kind"]').text()).toBe(i18n.global.t('gui.designer.lines.join_card'))
    const task = (await card('C')).get('[data-test="designer-canvas-node"]')
    expect(task.classes()).not.toContain('has-line')
    expect(task.attributes('style') ?? '').not.toContain('--flow-node-line')
    expect(task.text()).not.toContain('_02')
    expect(task.classes()).not.toContain('is-join')
    expect(task.attributes('data-line-no')).toBe('2')
    expect(isJoinNode({ kind: 'task', definition: { nodeType: 'join', docType: null, paletteItemId: 'join', label: '', assignee: null } })).toBe(true)
  })
})
