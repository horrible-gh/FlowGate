import { describe, expect, it } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'

const graph = (editable = true): FlowGraph => ({
  flowId: 'f1',
  nodes: ['a', 'b'].map((id) => ({
    id, kind: 'task', title: id, x: 0, y: 0, structureEditable: editable,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'task', label: id, assignee: null },
  })),
  edges: [],
})
const DISCARDS = new Map([['b', true]])
const TIP = '[data-test="designer-canvas-node-link-tip"]'

const mountCard = async (data: Partial<FlowGateNodeData>) => (await mountApp(FlowNodeCard, {
  props: { id: 'b', data: { kind: 'task', title: 'B', state: null, selected: false, ...data } }, stubs: commonStubs,
})).wrapper

describe('arrows at a discarded card', () => {
  it('the card is no end of a new arrow on an editable Canvas, and says so only there', () => {
    const [plain, discarded] = toVueFlowNodes(graph(), null, new Map(), { discards: DISCARDS })
    expect([plain.connectable, plain.data!.linkBlocked]).toEqual([true, undefined])
    expect([discarded.connectable, discarded.data!.connectable, discarded.data!.linkBlocked]).toEqual([false, undefined, true])
    expect(toVueFlowNodes(graph(false), null, new Map(), { discards: DISCARDS })[1].data!.linkBlocked).toBeUndefined()
  })

  it.each(['designer-canvas-node-link-blocked', 'designer-canvas-node-drop-blocked'])('%s tells why while the pointer is on it', async (area) => {
    const wrapper = await mountCard({ discarded: true, linkBlocked: true })
    expect(document.querySelector(TIP)).toBeNull()
    await wrapper.get(`[data-test="${area}"]`).trigger('mouseenter')
    expect(document.querySelector(TIP)?.textContent).toBe('폐기된 카드에는 선을 이을 수 없습니다')
    await wrapper.get(`[data-test="${area}"]`).trigger('mouseleave')
    expect(document.querySelector(TIP)).toBeNull()
  })

  it('a card that takes arrows has no blocked area', async () => {
    const wrapper = await mountCard({ connectable: true })
    expect(wrapper.find('[data-test="designer-canvas-node-link-blocked"], [data-test="designer-canvas-node-drop-blocked"]').exists()).toBe(false)
  })
})
