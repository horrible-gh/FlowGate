import { describe, expect, it } from 'vitest'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import { toFlowCanvas } from '@/features/project/flowCanvasApi'

const RAW_REF = { card_no: 3, local: '#3', short: 'F74-3', module_ref: 'v02test.F74-3', full: 'flowgate.v02test.F74-3' }
const REF = { cardNo: 3, local: '#3', short: 'F74-3', moduleRef: 'v02test.F74-3', full: 'flowgate.v02test.F74-3' }

const canvas = () => toFlowCanvas({
  flow_id: 'flowgate.v02test.0074', project_id: 'flowgate', ownership: { state: 'graph' }, flow_ref: { flow_no: 74, label: 'F74' },
  nodes: [
    { node_key: 'gn_a', kind: 'task', doc_type: 'T', title: 'Numbered', graph_node: { node_type: 'document' }, card_ref: RAW_REF },
    { node_key: 'gn_b', kind: 'task', doc_type: 'T', title: 'No number yet', graph_node: { node_type: 'document' }, card_ref: null },
    { node_key: 'gn_c', kind: 'task', doc_type: 'T', title: 'Older server', graph_node: { node_type: 'document' } },
  ],
  edges: [],
})

describe('card numbers from the Canvas read to the Canvas card', () => {
  it('carries the card reference as sent on the Canvas node and the graph node, null kept and absent staying absent', () => {
    const read = canvas()
    expect(read.nodes.map((node) => node.cardRef)).toEqual([REF, null, undefined])
    expect('cardRef' in read.nodes[2]).toBe(false)
    const graph = toFlowGraph(read)
    expect(graph.nodes.map((node) => node.cardRef)).toEqual([REF, null, undefined])
    expect('cardRef' in graph.nodes[2]).toBe(false)
  })

  it('gives the Canvas card data the local number and the short id only for a numbered card', () => {
    const [a, b, c] = toVueFlowNodes(toFlowGraph(canvas()), null)
    expect(a.data.cardLocal).toBe('#3')
    expect(a.data.cardShort).toBe('F74-3')
    for (const node of [b, c]) {
      expect('cardLocal' in node.data).toBe(false)
      expect('cardShort' in node.data).toBe(false)
    }
  })
})

describe('the Canvas card head', () => {
  const render = (data: Record<string, unknown>) =>
    mountApp(FlowNodeCard, {
      props: { id: 'gn_a', data: { kind: 'task', docType: 'T', title: '첨부파일 창', selected: false, state: null, ...data } },
      stubs: commonStubs,
    }).then(({ wrapper }) => wrapper)

  it('shows the local number right after the kind name with the short id as its hover, and the title hover names it too', async () => {
    const w = await render({ cardLocal: '#3', cardShort: 'F74-3' })
    const head = w.get('.flow-node-head')
    const kids = [...head.element.children].map((el) => el.getAttribute('data-test'))
    expect(kids.indexOf('designer-canvas-node-no')).toBe(kids.indexOf('designer-canvas-node-kind') + 1)
    const no = w.get('[data-test="designer-canvas-node-no"]')
    expect(no.text()).toBe('#3')
    expect(no.attributes('title')).toBe('F74-3')
    expect(w.get('[data-test="designer-canvas-node-title"]').attributes('title')).toBe('F74-3 · 첨부파일 창')
  })

  it('shows no number for a card without one and keeps the plain title hover', async () => {
    const w = await render({})
    expect(w.find('[data-test="designer-canvas-node-no"]').exists()).toBe(false)
    expect(w.get('[data-test="designer-canvas-node-title"]').attributes('title')).toBe('첨부파일 창')
  })
})
