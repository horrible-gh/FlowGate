import { describe, expect, it } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'

const graph = (): FlowGraph => ({
  flowId: 'f1',
  nodes: ['a', 'b'].map((id) => ({
    id, kind: 'task', title: id, x: 0, y: 0, structureEditable: true, movable: true,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'task', label: id, assignee: null },
  })),
  edges: [],
})
const DISCARDS = new Map([['b', true]])

const mountCard = async (data: Partial<FlowGateNodeData>) => (await mountApp(FlowNodeCard, {
  props: { id: 'b', data: { kind: 'task', title: 'B', state: null, selected: false, ...data } }, stubs: commonStubs,
})).wrapper

describe('arrows at a discarded card', () => {
  it('the card is no end of a new arrow on an editable Canvas but still moves', () => {
    const [plain, discarded] = toVueFlowNodes(graph(), null, new Map(), { discards: DISCARDS })
    expect([plain.connectable, plain.data!.connectable]).toEqual([true, true])
    expect([discarded.connectable, discarded.data!.connectable]).toEqual([false, undefined])
    expect([plain.draggable, discarded.draggable]).toEqual([true, true])
  })

  it('nothing on the card holds back its move or shows a tooltip under the pointer', async () => {
    const wrapper = await mountCard({ discarded: true })
    expect(wrapper.findAll('.nodrag, .nopan, .flow-node-link, .flow-node-drop')).toHaveLength(0)
    await wrapper.get('[data-test="designer-canvas-node"]').trigger('mouseenter')
    expect(document.querySelector('[role="tooltip"]')).toBeNull()
  })
})
