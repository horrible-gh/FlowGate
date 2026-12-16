import { useVueFlow, type GraphEdge } from '@testkit/seed/features/designer/vueFlowAccess'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent } from '@/features/designer/center/graph/flowGraphSource'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { mixedGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import {
  clickEdge,
  measuredCanvas,
  mountCanvasScreen,
  pressCanvasKey,
  recordedDrafts,
} from '@testkit/seed/features/designer/center/canvasScreen'

describe('FlowCanvas edge selection and removal', () => {
  beforeEach(() => {
    measuredCanvas()
  })

  it('selects an edge apart from nodes and removes a deletable one with Delete', async () => {
    const saved: FlowDraftContent[] = []
    const { wrapper, center } = await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts(saved) })
    const canvas = () => wrapper.get('[data-test="designer-canvas"]')
    center.selectNode('f1', 'gn_a')
    await settle(4)
    clickEdge('ge_ab')
    await settle(4)
    expect(canvas().attributes('data-selected-edge-id')).toBe('ge_ab')
    expect(canvas().attributes('data-selected-node-id')).toBe('')
    expect(useVueFlow('designer-canvas:f1').findEdge('ge_ab')?.data).toMatchObject({ selected: true, deletable: true })
    // Redrawing the Edges (here: the selection) keeps every drawn Edge of the Graph in Vue Flow.
    // The document relation is never drawn.
    expect(useVueFlow('designer-canvas:f1').edges.value.map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ge_ab'])
    pressCanvasKey(wrapper, 'Delete')
    await settle(4)
    await waitUntil(() => expect(saved.length).toBeGreaterThan(0))
    expect(canvas().attributes('data-selected-edge-id')).toBe('')
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ref:triggered_by:r>t'])
    expect(saved.at(-1)?.edges).toEqual([])
  })

  it('a progressed edge can be selected but never removed', async () => {
    const saved: FlowDraftContent[] = []
    const { wrapper, center } = await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts(saved) })
    const canvas = () => wrapper.get('[data-test="designer-canvas"]')
    clickEdge('seq:doc:r>doc:t')
    await settle(4)
    expect(canvas().attributes('data-selected-edge-id')).toBe('seq:doc:r>doc:t')
    expect(useVueFlow('designer-canvas:f1').findEdge('seq:doc:r>doc:t')?.data).toMatchObject({ selected: true, progressed: true, deletable: false })
    // The reference relation between the same two documents is not drawn at all.
    expect(useVueFlow('designer-canvas:f1').findEdge('ref:triggered_by:r>t')).toBeUndefined()
    expect(wrapper.findAll('[data-test="designer-canvas-edge"]').map((e) => e.attributes('data-edge-class'))).not.toContain('reference')
    pressCanvasKey(wrapper, 'Delete')
    pressCanvasKey(wrapper, 'Backspace')
    await settle(4)
    // Zero-delay saves would have run within these turns if a removal had been accepted.
    await settle(5)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ref:triggered_by:r>t', 'ge_ab'])
    expect(saved).toEqual([])
    // Selection still ends on a pane click / a node click / Escape.
    expect(canvas().attributes('data-selected-edge-id')).toBe('seq:doc:r>doc:t')
    pressCanvasKey(wrapper, 'Escape')
    await settle(4)
    expect(canvas().attributes('data-selected-edge-id')).toBe('')
    clickEdge('ge_ab')
    await settle(4)
    center.selectNode('f1', 'gn_b')
    await settle(4)
    expect(canvas().attributes('data-selected-edge-id')).toBe('')
  })

  it('keeps every Edge drawn when the Edges are handed to Vue Flow again after a new connection', async () => {
    await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts([]) })
    const flow = useVueFlow('designer-canvas:f1')
    expect(flow.edges.value.map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ge_ab'])
    flow.emits.connect({ source: 'gn_b', target: 'gn_a', sourceHandle: null, targetHandle: null })
    await settle(4)
    expect(flow.edges.value).toHaveLength(3)
    expect(flow.edges.value.slice(0, 2).map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ge_ab'])
  })

  it('a progressed draft edge stays even when the session is asked to remove it', async () => {
    const graph = mixedGraph()
    const done: FlowGraph = { ...graph, nodes: graph.nodes.map((n) => (n.id.startsWith('gn_') ? { ...n, state: 'done' } : n)) }
    const saved: FlowDraftContent[] = []
    const { center } = await mountCanvasScreen({ graph: done, source: recordedDrafts(saved) })
    expect(center.removeEdge('f1', 'ge_ab')).toBe(false)
    const flow = useVueFlow('designer-canvas:f1')
    flow.emits.edgeDoubleClick({ event: new MouseEvent('dblclick'), edge: flow.findEdge('ge_ab') as GraphEdge })
    // Zero-delay saves would have run within these turns if a removal had been accepted.
    await settle(5)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => e.id)).toEqual(['seq:doc:r>doc:t', 'ref:triggered_by:r>t', 'ge_ab'])
    expect(saved).toEqual([])
  })
})
