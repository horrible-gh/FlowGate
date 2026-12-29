import { describe, expect, it } from 'vitest'
import type { FlowCanvasLayoutInput, FlowCanvasLayoutResult } from '@/features/project'
import { canvas } from '@testkit/seed/features/designer/center/canvasReadFixture'
import { toVueFlowEdges, toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { CANVAS_COLLAPSE, createServerFlowGraphSource, toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'

describe('server Graph source', () => {
  it('maps the Canvas read onto the FlowGate Graph Model with meaning and layout fields', () => {
    const graph = toFlowGraph(canvas({ viewport: { x: -40, y: 12, zoom: 0.85 } }))
    expect(graph.flowId).toBe('f1')
    expect(graph.ownership).toBe('v01')
    expect(graph.viewport).toEqual({ x: -40, y: 12, zoom: 0.85 })
    expect(graph.nodes.map((n) => [n.id, n.x, n.positionSource, n.movable])).toEqual([
      ['doc:a', 0, 'auto', true], ['slot_b', 260, 'auto', true], ['doc:c', 520, 'auto', false],
    ])
    expect(graph.edges.map((e) => [e.id, e.edgeClass])).toEqual([['seq:doc:a>slot_b', 'execution'], ['ref:target:a>c', 'reference']])
  })

  it.each([['R', 'B'], ['B', 'R']])('shows the type of the root document and keeps the stored one in the definition (%s -> %s)', (stored, shown) => {
    const [start, other] = canvas().nodes
    const graphNode = { nodeType: 'document', label: 'Start', paletteItemId: null, assignee: null, rootBound: true }
    const graph = toFlowGraph(canvas({ nodes: [
      { ...start, docType: stored, displayDocType: shown, graphNode },
      { ...other, docType: stored, graphNode: { ...graphNode, rootBound: false } },
    ] }))
    expect(graph.nodes.map((n) => [n.docType, n.definition?.docType])).toEqual([[shown, stored], [stored, stored]])
  })

  it('is not sample data, reads through the store loader and saves layout in the transport shape', async () => {
    const saved: Array<[string, FlowCanvasLayoutInput]> = []
    const reads: unknown[][] = []
    const source = createServerFlowGraphSource({
      loadFlowCanvas: async (...args) => {
        reads.push(args)
        return canvas({ flowId: args[0] as string })
      },
      saveFlowCanvasLayout: async (flowId, input): Promise<FlowCanvasLayoutResult> => {
        saved.push([flowId, input])
        return { savedPositions: 1, viewportSaved: true, ignored: [{ nodeKey: 'slot_old', reason: 'retired' }] }
      },
    })
    expect(source.isSample).toBe(false)
    expect((await source.loadGraph('p', 'f9')).flowId).toBe('f9')
    await source.loadGraph('p', 'f9', 'draft')
    // every Canvas read leaves conversations out (no memo card for a new conversation).
    expect(CANVAS_COLLAPSE).toEqual(['conversation'])
    expect(reads).toEqual([['f9', 'latest', ['conversation']], ['f9', 'draft', ['conversation']]])
    const result = await source.saveLayout!('p', 'f9', { positions: [{ nodeId: 'doc:a', x: 1, y: 2 }], viewport: { x: 0, y: 0, zoom: 1 } })
    expect(saved).toEqual([['f9', { subflowKey: null, positions: [{ nodeKey: 'doc:a', x: 1, y: 2 }], viewport: { x: 0, y: 0, zoom: 1 } }]])
    expect(result).toEqual({ ignoredNodeIds: ['slot_old'] })

    // The inside of a subflow is read and saved under that subflow's key.
    await source.loadGraph('p', 'f9', undefined, 'gn_s')
    expect(reads.at(-1)).toEqual(['f9', 'latest', ['conversation'], 'gn_s'])
    await source.saveLayout!('p', 'f9', { positions: [], viewport: { x: 1, y: 1, zoom: 1 } }, 'gn_s')
    expect(saved.at(-1)).toEqual(['f9', { subflowKey: 'gn_s', positions: [], viewport: { x: 1, y: 1, zoom: 1 } }])
  })

  it('Vue Flow input: only movable Nodes are draggable and Edges carry their class', () => {
    const graph = toFlowGraph(canvas())
    expect(toVueFlowNodes(graph, null).map((n) => n.draggable)).toEqual([true, true, false])
    // both ends are done, so the execution Edge is progressed. the earlier implementation:
    // the reference relation is kept in the Graph but not drawn (no dashed fan-out from a document).
    expect(toVueFlowEdges(graph).map((e) => [e.id, e.data])).toEqual([
      ['seq:doc:a>slot_b', { edgeClass: 'execution', progressed: true, deletable: false }],
    ])
    const sample: FlowGraph = { flowId: 's', nodes: [{ id: 'n', kind: 'task', title: 't', x: 0, y: 0 }], edges: [] }
    expect(toVueFlowNodes(sample, null)[0].draggable).toBe(false)
  })
})
