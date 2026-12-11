import { useVueFlow, type GraphNode } from '@testkit/seed/features/designer/vueFlowAccess'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { mixedGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import { measuredCanvas, mountCanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'

/** Two cards: a requirement that is done and a design card that is a movable draft. */
function layoutGraph(ownership: string): FlowGraph {
  return {
    flowId: 'f1',
    ownership,
    viewport: null,
    nodes: [
      { id: 'doc:r', kind: 'requirement', title: 'R', state: 'done', x: 0, y: 0, positionSource: 'auto', movable: true },
      { id: 'slot_d', kind: 'design', title: 'D', state: 'draft', x: 260, y: 0, positionSource: 'auto', movable: true },
    ],
    edges: [{ id: 'seq:doc:r>slot_d', source: 'doc:r', target: 'slot_d', edgeClass: 'execution' }],
  }
}

describe('FlowCanvas with a server Graph', () => {
  beforeEach(() => {
    measuredCanvas()
    // Vue Flow's pane must sit above the other layers in the test document.
    const paneStyle = document.createElement('style')
    paneStyle.textContent = '.vue-flow__pane { z-index: 1; }'
    document.head.appendChild(paneStyle)
  })

  it('names design cards like the Palette and shows no ownership badge or empty-Graph text', async () => {
    const { wrapper } = await mountCanvasScreen({ graph: mixedGraph() })
    const kinds = wrapper.findAll('[data-test="designer-canvas-node-kind"]').map((k) => k.text())
    expect(kinds).toEqual(['요구사항', '작업', '로직', 'DB설계'])
    expect(wrapper.find('[data-test="designer-canvas-ownership"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-canvas-empty-graph"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-canvas"]').text()).not.toMatch(/담당|표시할 노드가 없습니다/)
  })

  it('shows neither the sample badge nor an ownership badge, whatever the ownership', async () => {
    for (const ownership of ['v01', 'conflict', 'unassigned', 'graph', 'someday']) {
      const { wrapper } = await mountCanvasScreen({ graph: layoutGraph(ownership) })
      expect(wrapper.find('[data-test="designer-canvas-sample"]').exists()).toBe(false)
      expect(wrapper.find('[data-test="designer-canvas-ownership"]').exists()).toBe(false)
      expect(wrapper.get('[data-test="designer-canvas"]').text()).not.toContain('담당')
      wrapper.unmount()
    }
  })

  it('turns a Node drop into a moved, saved position', async () => {
    const saves: FlowLayoutChange[] = []
    const { center } = await mountCanvasScreen({
      graph: layoutGraph('v01'),
      source: {
        saveLayout: async (_p, _f, change) => {
          saves.push(change)
          return { ignoredNodeIds: [] }
        },
      },
    })
    const flow = useVueFlow('designer-canvas:f1')
    const node = { ...flow.findNode('slot_d')!, position: { x: 400, y: 120 } } as GraphNode
    flow.emits.nodeDragStop({ event: new MouseEvent('mouseup'), node, nodes: [node], intersections: undefined } as never)
    await settle(4)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.nodes.find((n) => n.id === 'slot_d')).toMatchObject({ x: 400, y: 120 })
    await waitUntil(() => expect(saves).toHaveLength(1))
    expect(saves).toEqual([{ positions: [{ nodeId: 'slot_d', x: 400, y: 120 }], viewport: null }])
  })

  it('saves the Viewport only when a user pan or zoom ends', async () => {
    const saves: FlowLayoutChange[] = []
    const { center } = await mountCanvasScreen({
      graph: layoutGraph('v01'),
      source: {
        saveLayout: async (_p, _f, change) => {
          saves.push(change)
          return { ignoredNodeIds: [] }
        },
      },
    })
    const flow = useVueFlow('designer-canvas:f1')
    await flow.setViewport({ x: -40, y: -20, zoom: 0.5 })
    await settle(4)
    // A programmatic Viewport change would reach the zero-delay save queue within these turns.
    await settle(5)
    expect(center.activeView.value!.viewport).toEqual({ x: -40, y: -20, zoom: 0.5 })
    expect(saves).toEqual([])
    flow.emits.viewportChangeEnd({ x: -12, y: -34, zoom: 0.8 })
    await settle()
    await waitUntil(() => expect(saves).toHaveLength(1))
    expect(saves).toEqual([{ positions: [], viewport: { x: -12, y: -34, zoom: 0.8, width: 1000 } }])
  })
})
