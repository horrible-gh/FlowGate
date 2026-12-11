import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowDraftContent } from '@/features/designer/center/graph/flowGraphSource'
import { settle } from '@testkit/time/settle'
import { mixedGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import { measuredCanvas, mountCanvasScreen, recordedDrafts } from '@testkit/seed/features/designer/center/canvasScreen'

describe('FlowCanvas connections between draft nodes', () => {
  beforeEach(() => {
    measuredCanvas()
  })

  it('gives draft cards a start strip on every side and a whole-card drop area, with no handle dots', async () => {
    const { wrapper } = await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts([]) })
    const draftCard = wrapper.get('[data-test="designer-canvas-node"][data-node-id="gn_a"]')
    const handles = draftCard.findAll('.flow-node-handle')
    expect(handles.map((h) => h.classes().includes('is-connectable'))).toEqual([true, true, true, true, true])
    expect(handles.map((h) => h.classes().find((c) => /^vue-flow__handle-(left|right|top|bottom)$/.test(c)))).toEqual([
      'vue-flow__handle-left', 'vue-flow__handle-top', 'vue-flow__handle-right', 'vue-flow__handle-bottom', 'vue-flow__handle-left',
    ])
    // Target = the whole card (drop area); source = a strip along each of the four sides.
    expect(handles.map((h) => [h.classes().includes('flow-node-drop'), h.classes().includes('flow-node-link')])).toEqual([
      [true, false], [false, true], [false, true], [false, true], [false, true],
    ])
    expect(handles.slice(1).map((h) => h.attributes('data-handleid'))).toEqual(['top', 'right', 'bottom', 'left'])
    expect(handles.slice(1).map((h) => h.classes().find((c) => /^flow-node-link-/.test(c)))).toEqual([
      'flow-node-link-top', 'flow-node-link-right', 'flow-node-link-bottom', 'flow-node-link-left',
    ])
    expect(draftCard.findAll('.flow-node-handle *')).toHaveLength(0)
    const docCard = wrapper.get('[data-test="designer-canvas-node"][data-node-id="doc:r"]')
    expect(docCard.findAll('.flow-node-handle.is-connectable')).toHaveLength(0)
    expect(docCard.findAll('.flow-node-drop, .flow-node-link')).toHaveLength(0)
    expect(useVueFlow('designer-canvas:f1').connectionRadius.value).toBe(36)
  })

  it('a connection started from any side strip becomes the same draft edge', async () => {
    const saved: FlowDraftContent[] = []
    const { center } = await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts(saved) })
    const flow = useVueFlow('designer-canvas:f1')
    flow.emits.connect({ source: 'gn_a', target: 'gn_b', sourceHandle: 'bottom', targetHandle: null })
    await settle(4)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.filter((e) => e.editable).map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    flow.emits.connect({ source: 'gn_b', target: 'gn_a', sourceHandle: 'top', targetHandle: null })
    await settle(4)
    const again = center.state.graphs.f1
    expect(again?.status === 'ready' && again.graph.edges.filter((e) => e.editable).map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b'], ['gn_b', 'gn_a']])
  })

  it('while a connection is dragged the Canvas turns every draft card into a drop area', async () => {
    const { wrapper } = await mountCanvasScreen({ graph: mixedGraph(), source: recordedDrafts([]) })
    const canvas = wrapper.get('[data-test="designer-canvas"]')
    expect(canvas.classes()).not.toContain('is-connecting')
    const flow = useVueFlow('designer-canvas:f1')
    flow.emits.connectStart({ event: new MouseEvent('mousedown'), nodeId: 'gn_a', handleId: null, handleType: 'source' })
    await settle(4)
    expect(canvas.classes()).toContain('is-connecting')
    flow.emits.connectEnd(new MouseEvent('mouseup'))
    await settle(4)
    expect(canvas.classes()).not.toContain('is-connecting')
  })
})
